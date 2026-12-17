import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.contrib.auth import get_user_model
from django.core import mail
from playwright.sync_api import expect

from parametros.valores import guardar
from trabajos.errores import ErrorProceso
from trabajos.models import Contenido, Documento, Trabajo
from trabajos.procesadores import PROCESADORES, Salida
from trabajos.tareas import procesar

T = Contenido.Tipo
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def procesador(monkeypatch):
    def procesar_(d, avanzar):
        if d.abrir(T.ORIGINAL) == b"mal":
            raise ErrorProceso("documento_complejo")
        return Salida({T.RESULTADO: {"texto": "x", "tramos": []}})

    for tipo in ("texto", "lote"):
        monkeypatch.setitem(PROCESADORES, tipo, procesar_)


def crear(usuario, contenidos=("bien",), tipo="texto") -> Trabajo:
    t = Trabajo.objects.create(propietario=usuario, tipo=tipo)
    for i, c in enumerate(contenidos, 1):
        Documento.objects.create(trabajo=t, orden=i).guardar(T.ORIGINAL, c)
    return t


def terminar(t, cola):
    t.enviar({"procedimiento": "anonimizar"})
    while cola:
        procesar(cola.pop(0))
    t.refresh_from_db()
    return t


def usuario(client, nombre="usuario"):
    entrar(client, nombre)
    return get_user_model().objects.get(username=nombre)


def test_solo_ve_los_suyos_y_filtra(client, cola):
    yo = usuario(client)
    otro = get_user_model().objects.create(username="otro")
    terminar(crear(yo), cola)
    terminar(crear(yo, ["mal"]), cola)
    crear(yo, tipo="lote")  # borrador
    crear(otro)
    html = client.get("/trabajos/").content.decode()
    assert "3 trabajos" in html
    assert "1 trabajo<" in client.get("/trabajos/?estado=errores").content.decode()
    assert "1 trabajo<" in client.get("/trabajos/?tipo=lote").content.decode()
    assert (
        "Ningún" not in client.get("/trabajos/?estado=raro").content.decode()
    )  # un filtro desconocido se ignora
    assert (
        "No hay ningún trabajo con estos filtros."
        in client.get("/trabajos/?estado=cancelados").content.decode()
    )


def test_paginas(client):
    yo = usuario(client)
    for _ in range(30):
        crear(yo)
    html = client.get("/trabajos/?pagina=2").content.decode()
    assert "Mostrando 26–30 de 30" in html and "página 2 de 2" in html
    assert html.count('href="/trabajos/') - html.count('href="/trabajos/?') >= 5
    assert "Mostrando 1–10 de 30" in client.get("/trabajos/?tamano=10").content.decode()
    # Solo se admiten 10, 25, 50 o 100.
    assert "Mostrando 1–25 de 30" in client.get("/trabajos/?tamano=7").content.decode()


def test_aviso_en_la_aplicacion(client, cola):
    yo = usuario(client)
    bien, parcial = terminar(crear(yo), cola), terminar(crear(yo, ["bien", "mal"], tipo="lote"), cola)
    fallido = terminar(crear(yo, ["mal"]), cola)
    assert (bien.estado, parcial.estado, fallido.estado) == ("terminado", "parcial", "fallido")
    html = client.get("/").content.decode()
    assert '<span class="insignia">3<span class="oculto"> terminados sin consultar' in html
    html = client.get("/trabajos/").content.decode()
    assert "ha terminado correctamente" in html
    assert "ha terminado, pero algún documento no se ha podido procesar" in html
    assert "no se ha podido procesar." in html
    client.get(f"/trabajos/{bien.pk}/")
    assert '<span class="insignia">2' in client.get("/").content.decode()


def test_aviso_por_correo(client, cola, settings):
    settings.URL_PUBLICA = "https://anonimizador.ejemplo.es"
    guardar("avisos", {"activos": True, "remitente": "avisos@ejemplo.es"})
    yo = get_user_model().objects.create(username="ana", email="ana@ejemplo.es")
    t = crear(yo, ["Ana Ruiz, 12345678Z"])
    Documento.objects.filter(trabajo=t).get().guardar(T.NOMBRE, "expediente-ana-ruiz.pdf")
    terminar(t, cola)
    [m] = mail.outbox
    assert m.to == ["ana@ejemplo.es"] and m.from_email == "avisos@ejemplo.es" and not m.attachments
    assert m.subject == "Anonimizador: tu trabajo ha terminado correctamente"
    assert f"https://anonimizador.ejemplo.es/trabajos/{t.pk}/" in m.body
    assert not any(x in m.subject + m.body for x in ("Ana", "Ruiz", "12345678", "expediente"))
    terminar(crear(yo, ["mal"]), cola)
    assert mail.outbox[1].subject == "Anonimizador: tu trabajo no se ha podido procesar"


def test_sin_activar_no_se_envia_correo(cola):
    yo = get_user_model().objects.create(username="ana", email="ana@ejemplo.es")
    terminar(crear(yo), cola)
    assert mail.outbox == []


def test_un_fallo_del_correo_no_afecta_al_trabajo(cola, monkeypatch):
    guardar("avisos", {"activos": True, "remitente": "avisos@ejemplo.es"})

    def fallar(*a, **kw):
        raise ConnectionRefusedError

    monkeypatch.setattr("trabajos.avisos.send_mail", fallar)
    yo = get_user_model().objects.create(username="ana", email="ana@ejemplo.es")
    assert terminar(crear(yo), cola).estado == "terminado"


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, cola, ancho):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})
    entrar_en(p, "usuario")
    yo = get_user_model().objects.get(username="usuario")
    t = crear(yo)
    t.enviar({"procedimiento": "anonimizar"})
    menu(p, "Mis trabajos")
    expect(p.get_by_role("heading", level=1)).to_have_text("Mis trabajos")
    expect(p.get_by_role("cell", name="En espera")).to_be_visible()
    revisar(p)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    procesar(cola.pop())
    # Se actualiza sin recargar la página.
    expect(p.get_by_role("cell", name="Terminado", exact=True)).to_be_visible()
    expect(p.locator("#anuncios")).to_have_text("No queda ningún trabajo en proceso")
    revisar(p)
