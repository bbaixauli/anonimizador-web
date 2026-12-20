import threading
import time
from datetime import timedelta

import pytest
from ayuda_almacen import guardado
from ayuda_ldap import entrar
from celery import current_app
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.utils import timezone

from auditoria.models import Registro
from nucleo.cifrado import ErrorCifrado, cifrar, descifrar
from nucleo.logs import SinDatos
from parametros.valores import guardar
from trabajos import tareas
from trabajos.errores import Cancelado, ErrorProceso
from trabajos.models import Contenido, Documento, Trabajo
from trabajos.procesadores import PROCESADORES, Salida
from trabajos.tareas import procesar, recuperar

T = Contenido.Tipo
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def ana():
    return get_user_model().objects.create(username="ana")


@pytest.fixture
def cola(monkeypatch):
    """Mensajes enviados a la cola, que se procesan a mano."""
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append((*args, countdown)))
    return enviados


@pytest.fixture
def procesador(monkeypatch):
    def poner(funcion):
        monkeypatch.setitem(PROCESADORES, "texto", funcion)

    poner(lambda d, avanzar: Salida({T.RESULTADO: d.abrir(T.ORIGINAL).upper()}, {"PERSONA": 2}, ["revisar"]))
    return poner


def crear(usuario, n=1, tipo="texto") -> Trabajo:
    t = Trabajo.objects.create(propietario=usuario, tipo=tipo)
    for i in range(n):
        Documento.objects.create(trabajo=t, orden=i + 1).guardar(T.ORIGINAL, f"texto de Ana {i}")
    return t


def tipos(trabajo) -> set:
    return set(Contenido.objects.filter(documento__trabajo=trabajo).values_list("tipo", flat=True))


def test_proceso_completo(ana, cola, procesador):
    t = crear(ana)
    t.enviar({"modo": "token"})
    d = t.documentos.get()
    assert cola == [(str(d.pk), 0)]  # por la cola solo pasa el identificador
    procesar(str(d.pk))
    t.refresh_from_db()
    d.refresh_from_db()
    assert (t.estado, t.progreso, d.estado, d.resumen, d.avisos) == (
        "terminado",
        100,
        "terminado",
        {"PERSONA": 2},
        ["revisar"],
    )
    assert d.abrir(T.RESULTADO) == b"TEXTO DE ANA 0"
    assert tipos(t) == {"resultado"}  # el original se ha borrado
    assert timedelta(hours=23) < t.caduca - timezone.now() < timedelta(hours=25)
    r = Registro.objects.get()
    assert (r.operacion, r.usuario, r.trabajo, r.resultado) == ("terminar_trabajo", "ana", t.pk, "correcto")
    assert r.detalle == {
        "tipo": "texto",
        "documentos": 1,
        "fallidos": 0,
        "errores": [],
        "detecciones": {"PERSONA": 2},
    }


def test_repetir_el_mensaje_no_duplica_el_resultado(ana, cola, procesador):
    veces = []
    procesador(lambda d, avanzar: veces.append(1) or Salida({T.RESULTADO: "x"}))
    t = crear(ana)
    t.enviar({})
    for _ in range(3):
        procesar(cola[0][0])
    assert veces == [1] and Registro.objects.count() == 1


def test_dos_tareas_a_la_vez(ana, cola, procesador):
    barrera, veces = threading.Barrier(2), []

    def lento(d, avanzar):
        veces.append(1)
        time.sleep(0.2)
        return Salida({T.RESULTADO: "x"})

    procesador(lento)
    crear(ana).enviar({})

    def tarea():
        barrera.wait()
        try:
            procesar(cola[0][0])
        finally:
            connection.close()

    hilos = [threading.Thread(target=tarea) for _ in range(2)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    assert veces == [1]


def test_la_configuracion_queda_fijada(ana, cola, procesador):
    guardar("retencion", {"resultados": 5})
    t = crear(ana)
    t.enviar({"modo": "token"})
    guardar("retencion", {"resultados": 99})
    procesar(cola[0][0])
    t.refresh_from_db()
    assert t.configuracion["modo"] == "token" and t.configuracion["retencion"]["resultados"] == 5
    assert t.caduca - t.terminado == timedelta(hours=5)
    with pytest.raises(ValueError, match="ya se ha enviado"):
        t.enviar({"modo": "otro"})


def test_un_error_previsto_borra_el_original(ana, cola, procesador):
    def falla(d, avanzar):
        raise ErrorProceso("modelo_sin_configurar")

    procesador(falla)
    t = crear(ana)
    t.enviar({})
    procesar(cola[0][0])
    t.refresh_from_db()
    d = t.documentos.get()
    assert (t.estado, d.estado, d.error) == ("fallido", "fallido", "modelo_sin_configurar")
    assert "modelo de detección" in str(d.mensaje_error)
    assert tipos(t) == set() and len(cola) == 1
    assert Registro.objects.get().detalle["errores"] == ["modelo_sin_configurar"]


def test_un_error_pasajero_se_reintenta(ana, cola, procesador):
    def falla(d, avanzar):
        raise ErrorProceso("modelo_no_disponible", reintentable=True)

    procesador(falla)
    t = crear(ana)
    t.enviar({})
    for _ in range(2):
        procesar(cola[-1][0])
        assert t.documentos.get().estado == "en_cola" and tipos(t) == {"original"}
    assert [espera for _, espera in cola] == [0, 60, 120]
    procesar(cola[-1][0])
    assert t.documentos.get().estado == "fallido" and tipos(t) == set() and len(cola) == 3


def test_un_error_inesperado_no_llega_al_log(ana, cola, procesador, caplog):
    def falla(d, avanzar):
        raise RuntimeError(d.abrir(T.ORIGINAL).decode())

    procesador(falla)
    t = crear(ana)
    t.enviar({})
    procesar(cola[0][0])
    assert t.documentos.get().error == "interno"
    salida = "".join(SinDatos("{message}", style="{").format(r) for r in caplog.records)
    assert "RuntimeError" in salida and "texto de Ana" not in salida


def test_un_documento_erroneo_no_detiene_el_resto(ana, cola, procesador, monkeypatch):
    def segun(d, avanzar):
        if d.orden == 2:
            raise ErrorProceso("modelo_respuesta")
        return Salida({T.RESULTADO: "x"}, {"DNI": 1})

    monkeypatch.setitem(PROCESADORES, "lote", segun)
    t = crear(ana, 3, "lote")
    t.enviar({})
    for pk, _ in cola:
        assert Registro.objects.count() == 0
        procesar(pk)
    t.refresh_from_db()
    assert t.estado == "parcial"
    assert Registro.objects.get().detalle == {
        "tipo": "lote",
        "documentos": 3,
        "fallidos": 1,
        "errores": ["modelo_respuesta"],
        "detecciones": {"DNI": 2},
    }


def test_cancelar_detiene_la_tarea_en_curso(ana, cola, procesador):
    visto = []

    def cancela(d, avanzar):
        avanzar(10)
        assert Trabajo.objects.get().progreso == 10
        assert Trabajo.objects.get().cancelar()
        try:
            avanzar(50)
        except Cancelado:
            visto.append("cancelado")
            raise
        return Salida({T.RESULTADO: "x"})

    procesador(cancela)
    t = crear(ana)
    t.enviar({})
    procesar(cola[0][0])
    t.refresh_from_db()
    assert visto == ["cancelado"] and t.estado == "cancelado" and tipos(t) == set()
    assert not t.cancelar()


def test_si_se_cancela_al_final_no_se_guarda_el_resultado(ana, cola, procesador):
    procesador(lambda d, avanzar: Trabajo.objects.get().cancelar() and Salida({T.RESULTADO: "x"}))
    t = crear(ana)
    t.enviar({})
    procesar(cola[0][0])
    assert tipos(t) == set() and Trabajo.objects.get().estado == "cancelado"


# --- Recuperación


def test_se_recupera_lo_que_dejo_un_worker_muerto(ana, cola, procesador):
    t = crear(ana)
    t.enviar({})
    Documento.objects.update(
        estado="en_proceso", ejecucion=t.pk, latido=timezone.now() - timedelta(minutes=1)
    )
    recuperar()
    assert len(cola) == 1  # aún puede estar vivo
    Documento.objects.update(latido=timezone.now() - timedelta(minutes=3))
    recuperar()
    d = t.documentos.get()
    assert (d.estado, d.intentos, len(cola)) == ("en_cola", 1, 2)
    procesar(cola[-1][0])
    assert Trabajo.objects.get().estado == "terminado"


def test_el_worker_que_se_creia_muerto_no_guarda_nada(ana, cola, procesador):
    def revive(d, avanzar):
        Documento.objects.update(latido=timezone.now() - timedelta(minutes=3))
        recuperar()
        return Salida({T.RESULTADO: "antiguo"})

    procesador(revive)
    t = crear(ana)
    t.enviar({})
    procesar(cola[0][0])
    assert t.documentos.get().estado == "en_cola" and tipos(t) == {"original"}


def test_tras_varias_interrupciones_falla(ana, cola, procesador):
    t = crear(ana)
    t.enviar({})
    for _ in range(3):
        Documento.objects.update(estado="en_proceso", latido=timezone.now() - timedelta(minutes=3))
        recuperar()
    assert t.documentos.get().error == "interrumpido"
    assert Trabajo.objects.get().estado == "fallido" and tipos(t) == set()


def test_se_reenvian_los_mensajes_perdidos(ana, cola, procesador):
    crear(ana).enviar({})
    recuperar()
    assert len(cola) == 1
    Documento.objects.update(encolado=timezone.now() - timedelta(minutes=11))
    recuperar()
    recuperar()
    assert len(cola) == 2


def test_senal_de_vida_mientras_se_espera(ana, cola, procesador, monkeypatch):
    monkeypatch.setattr(tareas, "LATIDO", 0.05)
    instantes = []

    def espera(d, avanzar):
        # El hilo tarda en abrir su conexión a la base de datos, sobre todo en una máquina lenta.
        instantes.append(Documento.objects.get().latido)
        limite = time.monotonic() + 5
        while time.monotonic() < limite and Documento.objects.get().latido == instantes[0]:
            time.sleep(0.05)
        instantes.append(Documento.objects.get().latido)
        return Salida({T.RESULTADO: "x"})

    procesador(espera)
    crear(ana).enviar({})
    procesar(cola[0][0])
    assert instantes[0] < instantes[1]


# --- Propiedad


@pytest.mark.usefixtures("ldap_de_prueba")
@pytest.mark.parametrize("otro", ["gestor", "admin", "auditor"])
def test_nadie_ve_los_trabajos_ajenos(client, cola, otro):
    entrar(client, "usuario")
    t = crear(get_user_model().objects.get())
    t.enviar({})
    assert client.get(f"/trabajos/{t.pk}/").status_code == 200
    client.post("/salir/")
    entrar(client, otro)
    esperado = 404 if otro == "gestor" else 403  # ni el administrador ni el auditor tienen trabajos
    assert client.get(f"/trabajos/{t.pk}/").status_code == esperado
    assert client.post(f"/trabajos/{t.pk}/cancelar/").status_code == esperado
    get_user_model().objects.filter(username=otro).update(is_superuser=True)
    assert esperado == 403 or client.get(f"/trabajos/{t.pk}/").status_code == 404
    t.refresh_from_db()
    assert t.estado == "en_cola"


@pytest.mark.usefixtures("ldap_de_prueba")
def test_cancelar_desde_la_web(client, cola):
    entrar(client, "usuario")
    t = crear(get_user_model().objects.get())
    t.enviar({})
    r = client.post(f"/trabajos/{t.pk}/cancelar/", follow=True)
    assert "su contenido se ha borrado" in r.content.decode()
    assert Registro.objects.first().operacion == "cancelar_trabajo" and tipos(t) == set()


# --- Cifrado


def test_el_contenido_se_guarda_cifrado(ana):
    d = crear(ana).documentos.get()
    d.guardar(T.DETECCIONES, [{"texto": "Ñandú"}])
    for c in Contenido.objects.all():
        assert b"Ana" not in guardado(c) and b"and" not in guardado(c)
    assert d.abrir(T.ORIGINAL) == b"texto de Ana 0"
    assert d.abrir(T.RESULTADO) is None


def test_no_se_puede_intercambiar_el_contenido_de_dos_documentos(ana, settings):
    settings.ALMACEN_S3_URL = ""  # con el almacén, en test_almacen.py
    uno, otro = crear(ana, 2).documentos.all()
    Contenido.objects.filter(documento=uno).update(datos=Contenido.objects.get(documento=otro).datos)
    with pytest.raises(ErrorCifrado):
        uno.abrir(T.ORIGINAL)


def test_cambio_de_clave(settings):
    vieja, nueva = "a" * 32, "b" * 32
    settings.CLAVES_CIFRADO = [vieja]
    c = cifrar(b"hola", "x")
    assert c != cifrar(b"hola", "x")
    settings.CLAVES_CIFRADO = [nueva, vieja]
    assert descifrar(c, "x") == b"hola"
    reciente = cifrar(b"hola", "x")
    settings.CLAVES_CIFRADO = [nueva]
    assert descifrar(reciente, "x") == b"hola"
    with pytest.raises(ErrorCifrado):
        descifrar(c, "x")
    with pytest.raises(ErrorCifrado):
        descifrar(reciente[:-1] + bytes([reciente[-1] ^ 1]), "x")
    with pytest.raises(ErrorCifrado):
        descifrar(b"", "x")


@pytest.mark.parametrize("claves", [[], ["corta"]])
def test_no_se_cifra_con_una_clave_debil(settings, claves):
    settings.CLAVES_CIFRADO = claves
    with pytest.raises(ImproperlyConfigured):
        cifrar(b"", "x")


def test_tareas_periodicas_registradas():
    for t in current_app.conf.beat_schedule.values():
        assert t["task"] in current_app.tasks
