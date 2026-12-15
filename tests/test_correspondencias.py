import csv
import io
import threading
import time
from datetime import timedelta

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone

from auditoria.models import Registro
from motor.analisis import Hallazgo
from motor.sustitucion import Entidad, Modo, Procedimiento, Sustituidor
from trabajos import correspondencias
from trabajos.errores import Cancelado, ErrorProceso
from trabajos.models import Contenido, Correspondencias, Documento, Trabajo
from trabajos.procesadores import PROCESADORES, Salida
from trabajos.tareas import caducar_correspondencias, procesar

T = Contenido.Tipo
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


def terminado(usuario, entidades=None, estado="terminado") -> Trabajo:
    """Trabajo acabado con su tabla de correspondencias."""
    t = Trabajo.objects.create(propietario=usuario, tipo="texto", estado="en_proceso")
    with correspondencias.entidades(t) as e:
        e |= entidades or {"PERSONA:ana ruiz": Entidad("PERSONA", "[PER_1]", ["Ana Ruiz", "RUIZ, ANA"])}
    Documento.objects.create(trabajo=t, estado=estado)
    t.configuracion = {"retencion": {"resultados": 1, "correspondencias": 30}}
    t.save()
    t.cerrar_si_procede()
    return t


@pytest.fixture
def ana():
    return get_user_model().objects.create(username="ana")


@pytest.fixture
def gestor(client, ldap_de_prueba):
    """Única cuenta del directorio de prueba que puede descargar las correspondencias."""
    entrar(client, "gestor")
    return get_user_model().objects.get(username="gestor")


def filas(respuesta):
    return list(csv.reader(io.StringIO(respuesta.content.decode("utf-8-sig")), delimiter=";"))


# --- Almacenamiento


def test_se_guarda_cifrada_y_caduca(ana):
    t = terminado(ana)
    c = Correspondencias.objects.get()
    assert b"Ana" not in bytes(c.datos)
    assert c.caduca - t.terminado == timedelta(days=30)
    c.caduca = timezone.now() - timedelta(seconds=1)
    c.save()
    caducar_correspondencias()
    caducar_correspondencias()
    assert not Correspondencias.objects.exists()
    r = Registro.objects.get()
    assert (r.operacion, r.detalle) == ("caducar_correspondencias", {"registros": 1})


def test_si_el_trabajo_falla_o_se_cancela_se_borra(ana):
    terminado(ana, estado="fallido")
    assert not Correspondencias.objects.exists()
    t = Trabajo.objects.create(propietario=ana, tipo="texto", estado="en_proceso")
    with correspondencias.entidades(t) as e:
        e["x"] = Entidad("PERSONA", "[PER_1]", ["Ana"])
    t.cancelar()
    assert not Correspondencias.objects.exists()
    with pytest.raises(Cancelado), correspondencias.entidades(t):
        pass


def test_si_falla_la_transformacion_no_se_guarda(ana):
    t = Trabajo.objects.create(propietario=ana, tipo="texto", estado="en_proceso")
    with pytest.raises(ErrorProceso), correspondencias.entidades(t) as e:
        e["x"] = Entidad("PERSONA", "[PER_1]", ["Ana"])
        raise ErrorProceso("interno")
    assert not Correspondencias.objects.exists()


def test_documentos_simultaneos_comparten_seudonimos(ana):
    t = Trabajo.objects.create(propietario=ana, tipo="lote", estado="en_proceso")
    barrera, textos = threading.Barrier(4), []

    def transformar(propio):
        barrera.wait()
        try:
            with correspondencias.entidades(t) as e:
                s = Sustituidor(Procedimiento.PSEUDONIMIZAR, Modo.TOKENIZAR, entidades=e)
                time.sleep(0.05)
                h = [Hallazgo(0, 3, "PERSONA", "PERSONA:ana"), Hallazgo(4, 6, "PERSONA", f"PERSONA:{propio}")]
                textos.append(s.transformar(f"Ana {propio}", h).texto)
        finally:
            connection.close()

    hilos = [threading.Thread(target=transformar, args=[f"P{i}"]) for i in range(4)]
    [h.start() for h in hilos]
    [h.join() for h in hilos]
    comunes, propios = zip(*(x.split() for x in textos), strict=True)
    assert len(set(comunes)) == 1 and len({*comunes, *propios}) == 5


def test_al_anonimizar_no_hay_tabla(ana, cola, monkeypatch):
    def procesador(d, avanzar):
        with correspondencias.entidades(d.trabajo) as e:
            s = Sustituidor(Procedimiento.ANONIMIZAR, Modo.SUSTITUIR, entidades=e)
            r = s.transformar("Ana", [Hallazgo(0, 3, "PERSONA", "PERSONA:ana")])
        return Salida({T.RESULTADO: r.texto})

    monkeypatch.setitem(PROCESADORES, "texto", procesador)
    t = Trabajo.objects.create(propietario=ana, tipo="texto")
    Documento.objects.create(trabajo=t)
    t.enviar({})
    procesar(cola[0])
    t.refresh_from_db()
    assert t.estado == "terminado" and not Correspondencias.objects.exists()


# --- Descarga y borrado


def test_descarga(client, gestor):
    t = terminado(gestor)
    Registro.objects.all().delete()
    assert "Descargar la tabla" in client.get(f"/trabajos/{t.pk}/").content.decode()
    r = client.get(f"/trabajos/{t.pk}/correspondencias/")
    assert filas(r) == [
        ["Seudónimo", "Tipo de dato", "Dato original"],
        ["[PER_1]", "Nombres y apellidos", "Ana Ruiz"],
        ["[PER_1]", "Nombres y apellidos", "RUIZ, ANA"],
    ]
    assert r["Cache-Control"] == "no-store" and "attachment" in r["Content-Disposition"]
    a = Registro.objects.get()
    assert (a.operacion, a.usuario, a.trabajo, a.detalle) == (
        "descargar_correspondencias",
        "gestor",
        t.pk,
        {},
    )


def test_no_se_ejecutan_formulas(client, gestor):
    t = terminado(
        gestor, {"x": Entidad("URL", "[URL_1]", ['=HYPERLINK("http://x")', "+34 600 000 001", "a;b"])}
    )
    r = client.get(f"/trabajos/{t.pk}/correspondencias/")
    assert [f[2] for f in filas(r)[1:]] == ['\'=HYPERLINK("http://x")', "'+34 600 000 001", "a;b"]


def test_borrado(client, gestor):
    t = terminado(gestor)
    ruta = f"/trabajos/{t.pk}/correspondencias/borrar/"
    assert "No se puede deshacer" in client.get(ruta).content.decode()
    assert Correspondencias.objects.exists()
    Registro.objects.all().delete()
    assert "se ha borrado" in client.post(ruta, follow=True).content.decode()
    assert not Correspondencias.objects.exists() and Trabajo.objects.exists()
    assert Registro.objects.get().operacion == "borrar_correspondencias"
    assert client.get(f"/trabajos/{t.pk}/correspondencias/").status_code == 404


def test_caducada_o_sin_terminar_no_se_descarga(client, gestor):
    t = terminado(gestor)
    for caduca in (timezone.now() - timedelta(seconds=1), None):
        Correspondencias.objects.update(caduca=caduca)
        assert client.get(f"/trabajos/{t.pk}/correspondencias/").status_code == 404
        assert "correspondencias" not in client.get(f"/trabajos/{t.pk}/").content.decode()


def test_ni_con_permiso_se_ven_las_ajenas(client, gestor, ana):
    t = terminado(ana)
    for ruta in ("", "borrar/"):
        assert client.get(f"/trabajos/{t.pk}/correspondencias/{ruta}").status_code == 404
    assert client.post(f"/trabajos/{t.pk}/correspondencias/borrar/").status_code == 404
    assert Correspondencias.objects.exists()


@pytest.mark.usefixtures("ldap_de_prueba")
def test_sin_permiso_no_se_puede_saber_si_existe(client):
    entrar(client, "usuario")
    yo = get_user_model().objects.get()
    con, sin = terminado(yo), terminado(yo)
    Correspondencias.objects.filter(pk=sin.pk).delete()
    for ruta in ("", "borrar/"):
        uno, otro = (client.get(f"/trabajos/{pk}/correspondencias/{ruta}") for pk in (con.pk, sin.pk))
        assert uno.status_code == otro.status_code == 403
    paginas = [client.get(f"/trabajos/{t.pk}/").content.decode().lower() for t in (con, sin)]
    assert all("correspondencias" not in p and "seudónimo" not in p for p in paginas)
