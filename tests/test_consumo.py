import threading

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model
from django.db import connection

from auditoria.models import Registro
from parametros.valores import guardar
from trabajos import consumo
from trabajos.errores import ErrorProceso
from trabajos.models import Consumo, Contenido, Documento, Trabajo
from trabajos.procesadores import PROCESADORES, Salida
from trabajos.tareas import procesar

T = Contenido.Tipo
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def procesador(monkeypatch):
    def procesar_(d, avanzar):
        if d.abrir(T.ORIGINAL) == b"mal":
            raise ErrorProceso("interno")
        uso = {"caracteres": 12, "tokens_entrada": 100, "tokens_salida": 10, "llamadas": 1}
        return Salida({T.RESULTADO: {"texto": "x", "tramos": []}}, uso=uso)

    for tipo in ("texto", "lote"):
        monkeypatch.setitem(PROCESADORES, tipo, procesar_)


@pytest.fixture
def ana():
    return get_user_model().objects.create(username="ana")


def crear(usuario, contenidos=("bien",), tipo="texto", paginas=0) -> Trabajo:
    t = Trabajo.objects.create(propietario=usuario, tipo=tipo)
    for i, c in enumerate(contenidos, 1):
        Documento.objects.create(trabajo=t, orden=i, paginas=paginas).guardar(T.ORIGINAL, c)
    return t


def terminar(t, cola):
    superados = t.enviar({"procedimiento": "anonimizar"})
    while cola:
        procesar(cola.pop(0))
    return superados


def limites(**valores):
    guardar("limites", {"activos": True} | valores)


def test_se_cuenta_lo_consumido(ana, cola):
    terminar(crear(ana, ["bien", "bien"], tipo="lote", paginas=3), cola)
    [a, b] = Consumo.objects.order_by("documento")
    assert {a.estado, b.estado} == {"consumido"}
    assert (a.paginas, a.caracteres, a.tokens_entrada, a.tokens_salida, a.llamadas) == (3, 12, 100, 10, 1)
    assert a.segundos >= 0 and a.usuario == ana
    assert consumo.totales(Consumo.objects.all()) | {"segundos": 0} == {
        "documentos": 2,
        "paginas": 6,
        "caracteres": 24,
        "tokens_entrada": 200,
        "tokens_salida": 20,
        "tokens": 220,
        "segundos": 0,
    }


def test_lo_fallido_y_lo_cancelado_no_cuenta(ana, cola):
    terminar(crear(ana, ["mal"]), cola)
    t = crear(ana)
    t.enviar({})
    t.cancelar()
    assert set(Consumo.objects.values_list("estado", flat=True)) == {"anulado"}
    assert consumo.totales(Consumo.objects.all())["documentos"] == 0


def test_sin_limites_por_defecto(ana, cola):
    guardar("limites", {"usuario_documentos_dia": 1, "modo": "bloqueo"})  # sin activar
    for _ in range(3):
        assert terminar(crear(ana), cola) == []


def test_bloqueo(ana, cola):
    limites(modo="bloqueo", usuario_documentos_dia=2)
    terminar(crear(ana), cola)
    t = crear(ana, ["bien", "bien"], tipo="lote")
    with pytest.raises(consumo.LimiteSuperado) as e:
        t.enviar({})
    assert [s.clave for s in e.value.superados] == ["usuario_documentos_dia"]
    t.refresh_from_db()
    assert t.estado == "borrador" and Consumo.objects.filter(trabajo=t.pk).count() == 0
    otra = get_user_model().objects.create(username="otra")  # el límite es por persona
    assert terminar(crear(otra), cola) == []


def test_aviso(ana, cola):
    limites(modo="aviso", usuario_paginas_mes=5)
    superados = terminar(crear(ana, ["bien", "bien"], tipo="lote", paginas=3), cola)
    assert [s.clave for s in superados] == ["usuario_paginas_mes"]
    assert "límite tuyo de páginas de este mes" in superados[0].mensaje
    assert Trabajo.objects.get().estado == "terminado"


def test_tokens_con_lo_ya_consumido(ana, cola):
    limites(modo="bloqueo", sistema_tokens_mes=200)
    terminar(crear(ana), cola)  # 110 tokens
    terminar(crear(get_user_model().objects.create(username="otra")), cola)  # 220 en total
    with pytest.raises(consumo.LimiteSuperado):
        crear(ana).enviar({})


def test_dos_envios_a_la_vez_no_superan_el_limite(ana, cola):
    limites(modo="bloqueo", usuario_documentos_dia=1)
    trabajos = [crear(ana), crear(ana)]
    barrera, resultados = threading.Barrier(2), []

    def enviar(t):
        try:
            barrera.wait()
            t.enviar({})
            resultados.append("enviado")
        except consumo.LimiteSuperado:
            resultados.append("bloqueado")
        finally:
            connection.close()

    hilos = [threading.Thread(target=enviar, args=(t,)) for t in trabajos]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert sorted(resultados) == ["bloqueado", "enviado"]
    assert Consumo.objects.count() == 1


@pytest.mark.usefixtures("ldap_de_prueba")
def test_en_el_asistente_y_en_mi_consumo(client, cola):
    limites(modo="bloqueo", usuario_documentos_dia=1)
    entrar(client, "usuario")
    for i in range(2):
        r = client.post("/texto/", {"texto": "Hola"})
        base = r["Location"].removesuffix("modo/")
        client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
        r = client.post(f"{base}datos/", {"infotipos": ["DNI"]}, follow=True)
    html = r.content.decode()
    assert "Se supera el límite tuyo de documentos de hoy. El trabajo no se ha enviado." in html
    assert Trabajo.objects.filter(estado="borrador").count() == 1
    registro = Registro.objects.get(operacion="superar_limite")
    assert registro.resultado == "rechazado" and registro.detalle == {"limites": ["usuario_documentos_dia"]}
    while cola:
        procesar(cola.pop(0))
    html = client.get("/consumo/").content.decode()
    assert '<td>Hoy</td><td>Documentos</td><td class="numero">1</td><td class="numero">1</td>' in html
    assert "Sin límite" in html
