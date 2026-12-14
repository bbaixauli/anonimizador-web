"""Accesibilidad y asistente, con un navegador real: `uv run playwright install chromium`."""

import os
import re
from pathlib import Path

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from parametros.secciones import SECCIONES

AXE = (Path(__file__).parent / "recursos/axe-4.14.1.min.js").read_text(encoding="utf-8")
NIVELES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"]
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.urls("urls_prueba"),
    pytest.mark.usefixtures("ldap_de_prueba"),
]


@pytest.fixture(scope="module")
def navegador():
    """Se cierra al acabar el módulo: su bucle de eventos impediría usar otro en los demás tests."""
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_playwright() as p:
        yield p.chromium.launch()
    del os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]


@pytest.fixture
def web(navegador, live_server, settings):
    settings.SESSION_COOKIE_SECURE = settings.CSRF_COOKIE_SECURE = False
    page = navegador.new_context(locale="es-ES").new_page()
    page.set_default_timeout(5000)
    errores = []
    page.on("pageerror", errores.append)
    page.on("console", lambda m: errores.append(m.text) if "Content Security" in m.text else None)
    page.ir = lambda ruta: page.goto(live_server.url + ruta)
    yield page
    page.context.close()
    assert not errores


@pytest.fixture
def dentro(web):
    web.ir("/acceso/")
    web.get_by_label("Nombre de usuario").fill("usuario")
    web.get_by_label("Contraseña").fill("desarrollo")
    web.keyboard.press("Enter")
    expect(web.get_by_role("heading", level=1)).to_have_text("Anonimizador")
    return web


def revisar(page):
    page.evaluate(AXE)  # por el protocolo de depuración: la política de contenido no lo bloquea
    r = page.evaluate("n => axe.run({runOnly: {type: 'tag', values: n}})", NIVELES)
    assert not [(v["id"], [n["html"] for n in v["nodes"]]) for v in r["violations"]]


def test_paginas_publicas(web):
    for ruta in ("/acceso/", "/accesibilidad/"):
        web.ir(ruta)
        revisar(web)


def test_errores_de_acceso(web):
    web.ir("/acceso/")
    web.get_by_role("button", name="Entrar").click()
    resumen = web.get_by_role("alert").filter(has_text="Revisa lo siguiente")
    expect(resumen).to_be_focused()
    expect(web).to_have_title(re.compile("^Error: Acceso"))
    resumen.get_by_role("link", name="Contraseña").click()
    expect(web.get_by_label("Contraseña")).to_be_focused()
    revisar(web)


@pytest.mark.parametrize("ancho", [1280, 320])
def test_paginas_con_sesion(dentro, ancho):
    dentro.set_viewport_size({"width": ancho, "height": 800})
    for ruta in ("/", "/no-existe/", "/prohibido/", "/ejemplo/contenido/"):
        dentro.ir(ruta)
        revisar(dentro)
        # A 320 px (equivale a ampliar al 400 %) no debe hacer falta desplazarse en horizontal.
        assert dentro.evaluate("document.documentElement.scrollWidth <= innerWidth"), ruta


def test_configuracion(web):
    web.ir("/acceso/?next=/administracion/configuracion/")
    web.get_by_label("Nombre de usuario").fill("admin")
    web.get_by_label("Contraseña").fill("desarrollo")
    web.keyboard.press("Enter")
    for ancho in (1280, 320):
        web.set_viewport_size({"width": ancho, "height": 800})
        for nombre in SECCIONES:
            web.ir(f"/administracion/configuracion/{nombre}/")
            revisar(web)
            assert web.evaluate("document.documentElement.scrollWidth <= innerWidth"), nombre


def test_asistente_solo_con_teclado(dentro):
    p = dentro
    tecla = p.keyboard.press
    titulo = p.get_by_role("heading", level=1)
    p.ir("/ejemplo/contenido/")
    tecla("Tab")
    expect(p.get_by_role("link", name="Saltar al contenido")).to_be_focused()
    tecla("Enter")
    tecla("Tab")
    expect(p.get_by_label("Texto")).to_be_focused()
    p.keyboard.type("Hola")
    tecla("Tab")
    tecla("Enter")
    expect(titulo).to_have_text("Procedimiento")
    expect(titulo).to_be_focused()  # el cambio se anuncia
    expect(p).to_have_title(re.compile(r"Procedimiento \(paso 2 de 4\)"))
    expect(p).to_have_url(re.compile("/ejemplo/procedimiento/$"))
    revisar(p)
    tecla("Tab")
    tecla("ArrowDown")
    tecla("Enter")
    expect(titulo).to_have_text("Modo")
    assert p.get_by_label("Modo:").locator("option").all_text_contents() == ["Tokenizar"]
    revisar(p)
    tecla("Tab")
    tecla("Tab")
    tecla("Space")
    expect(p.get_by_label("Modo seguro")).to_be_checked()
    tecla("Tab")
    tecla("Enter")
    expect(titulo).to_have_text("Infotipos")
    # Sin elegir ninguno: el foco va al resumen de errores.
    p.get_by_role("button", name="Procesar").focus()
    tecla("Enter")
    expect(p.get_by_text("Revisa lo siguiente").locator("..")).to_be_focused()
    revisar(p)
    # Volver no pierde nada.
    p.get_by_role("button", name="Volver al paso anterior").focus()
    tecla("Enter")
    expect(titulo).to_have_text("Modo")
    expect(p.get_by_label("Modo seguro")).to_be_checked()
    for esperado in ("Procedimiento", "Contenido"):
        p.get_by_role("button", name="Volver al paso anterior").click()
        expect(titulo).to_have_text(esperado)
    expect(p.get_by_label("Texto")).to_have_value("Hola")


def test_fallo_de_conexion(dentro):
    dentro.ir("/ejemplo/contenido/")
    dentro.get_by_label("Texto").fill("Hola")
    dentro.route("**/ejemplo/**", lambda r: r.abort())
    dentro.get_by_role("button", name="Continuar").click()
    aviso = dentro.get_by_role("alert").filter(has_text="No se ha podido completar")
    expect(aviso).to_be_focused()
    expect(dentro.get_by_label("Texto")).to_have_value("Hola")


# --- Sin navegador: el asistente funciona sin JavaScript


def ir(client, paso, **datos):
    return client.post(reverse("ejemplo", args=[paso]), datos)


def test_no_se_pueden_saltar_pasos(client):
    entrar(client, "usuario")
    assert client.get("/ejemplo/infotipos/")["Location"] == "/ejemplo/contenido/"
    ir(client, "contenido", texto="Hola")
    assert client.get("/ejemplo/infotipos/")["Location"] == "/ejemplo/procedimiento/"
    assert client.get("/ejemplo/otro/").status_code == 404


def test_un_cambio_anterior_obliga_a_revisar_lo_que_invalida(client):
    entrar(client, "usuario")
    ir(client, "contenido", texto="Hola")
    ir(client, "procedimiento", procedimiento="a")
    assert ir(client, "modo", modo="e").status_code == 302
    ir(client, "procedimiento", procedimiento="p")  # al pseudonimizar no se puede enmascarar
    assert client.get("/ejemplo/infotipos/")["Location"] == "/ejemplo/modo/"
    ir(client, "modo", modo="t")
    r = ir(client, "infotipos", tipos=["P", "D"])
    assert r.context["limpios"]["infotipos"] == {"tipos": ["P", "D"]}
    assert r.context["limpios"]["modo"] == {"modo": "t", "seguro": False}


def test_volver_guarda_aunque_no_sea_valido(client):
    entrar(client, "usuario")
    ir(client, "contenido", texto="Hola")
    ir(client, "procedimiento", procedimiento="a")
    ir(client, "modo", modo="e", seguro="on", atras="1")
    r = ir(client, "contenido", texto="x" * 60)
    assert r.context["form"].has_error("texto", "max_length")
    assert client.get("/ejemplo/contenido/").context["form"].data["texto"] == "x" * 60


def test_paginas_de_error(client):
    entrar(client, "usuario")
    client.raise_request_exception = False
    r = client.get("/fallo/")
    assert r.status_code == 500 and "Se ha producido un error" in r.content.decode()
    assert "default-src 'self'" in r["Content-Security-Policy"]
    assert "No tienes permiso" in client.get("/prohibido/").content.decode()
    assert get_user_model().objects.count() == 1


def test_sin_ficha_csrf_se_explica(settings):
    from django.test import Client

    r = Client(enforce_csrf_checks=True).post("/acceso/", {"username": "a", "password": "b"}, secure=True)
    assert r.status_code == 403 and "El formulario ha caducado" in r.content.decode()
