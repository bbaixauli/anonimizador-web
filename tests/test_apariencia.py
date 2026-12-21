"""Apariencia configurable: colores con contraste suficiente, tipos de letra y textos."""

import re

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from playwright.sync_api import expect

from auditoria.models import Operacion, Registro
from nucleo.contraste import contraste, mezclar, parejas
from parametros.secciones import Apariencia
from parametros.valores import guardar

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]

DEFECTOS = {k: c.initial for k, c in Apariencia.base_fields.items()}
# Los valores del Ayuntamiento de Valladolid (docs/apariencia.md): deben cumplir todos los contrastes.
VALLADOLID = DEFECTOS | {
    "organizacion": "Ayuntamiento de Valladolid",
    "cabecera": "#980046",
    "marca": "#980046",
    "marca_oscuro": "#4e1036",
    "enlace": "#7a0038",
    "marca_suave": "#fbeff4",
    "texto": "#1f1a1c",
    "texto_secundario": "#5c5458",
    "borde_control": "#8a8286",
    "linea": "#d9d3d6",
    "fondo": "#ffffff",
    "fondo_alt": "#f6f3f4",
    "foco": "#005fcc",
    "error": "#b3261e",
    "exito": "#1e6b3a",
    "aviso": "#8a5a00",
    "info": "#0b5c8a",
    "fuente": '"Trebuchet MS", "Segoe UI", Arial, sans-serif',
    "fuente_mono": 'Consolas, "Courier New", monospace',
    # Modo oscuro: fondo, texto y marca del manual de estilos (3.1); el resto, elegidos para cumplir.
    "modo_oscuro": "sistema",
    "oscuro_cabecera": "#4e1036",
    "oscuro_sobre_cabecera": "#ffffff",
    "oscuro_marca": "#f08db8",
    "oscuro_marca_oscuro": "#f6b5d2",
    "oscuro_sobre_marca": "#1a1416",
    "oscuro_enlace": "#f4a3c7",
    "oscuro_marca_suave": "#3a2330",
    "oscuro_texto": "#ede6e9",
    "oscuro_texto_secundario": "#b9adb2",
    "oscuro_borde_control": "#8f8489",
    "oscuro_linea": "#3a3135",
    "oscuro_fondo": "#1a1416",
    "oscuro_fondo_alt": "#251d20",
    "oscuro_foco": "#7fb6ff",
    "oscuro_error": "#ff8a80",
    "oscuro_exito": "#6fd49a",
    "oscuro_aviso": "#f0b85a",
    "oscuro_info": "#7cc4f0",
}


def test_contraste_segun_wcag():
    assert round(contraste("#ffffff", "#000000"), 2) == 21
    assert round(contraste("#980046", "#ffffff"), 2) == 8.67  # el valor del manual de estilos
    assert mezclar("#ff0000", "#ffffff", 0.5) == "#ff8080"


@pytest.mark.parametrize("valores", [DEFECTOS, VALLADOLID], ids=["por defecto", "Valladolid"])
def test_los_valores_documentados_cumplen_todos_los_contrastes(valores):
    assert [p["pareja"] for p in parejas(valores) if not p["cumple"]] == []
    assert [p["pareja"] for p in parejas(Apariencia.oscuros(valores), oscuro=True) if not p["cumple"]] == []
    assert Apariencia(valores).is_valid()


def test_no_se_guarda_un_modo_oscuro_sin_contraste(client):
    entrar(client, "admin")
    r = client.post("/administracion/configuracion/apariencia/", DEFECTOS | {"oscuro_texto": "#3a4450"})
    assert "Modo oscuro: Texto sobre el fondo: el contraste es" in r.content.decode()
    assert not Registro.objects.filter(operacion=Operacion.CAMBIAR_CONFIGURACION).exists()


def test_el_tema_oscuro_solo_si_se_activa(client):
    from nucleo.apariencia import css

    claro = css(DEFECTOS)
    assert "prefers-color-scheme" not in claro and "color-scheme: light;" in claro
    oscuro = css(VALLADOLID)
    bloque = oscuro.split("@media (prefers-color-scheme: dark)", 1)[1]
    assert "color-scheme: dark;" in bloque
    assert "--color-fondo: #1a1416;" in bloque and "--color-sobre-cabecera: #ffffff;" in bloque
    assert "--color-peligro-oscuro: color-mix(in srgb, var(--color-error) 75%, #ffffff);" in bloque
    # Fuera del bloque, los colores claros.
    assert "--color-fondo: #ffffff;" in oscuro.split("@media", 1)[0]


def test_no_se_guarda_un_color_sin_contraste_suficiente(client):
    entrar(client, "admin")
    r = client.post("/administracion/configuracion/apariencia/", DEFECTOS | {"texto": "#bbbbbb"})
    html = r.content.decode()
    assert "Texto sobre el fondo: el contraste es 1.92:1 y debe ser al menos 4.5:1" in html
    assert not Registro.objects.filter(operacion=Operacion.CAMBIAR_CONFIGURACION).exists()


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("marca", "red"),
        ("marca", "#12345g"),
        ("fuente", "Arial; } body { display: none"),
        ("fuente", "url(https://ejemplo.test/fuente.woff)"),
        ("soporte_enlace", "javascript:alert(1)"),
    ],
)
def test_no_se_admite_css_ni_enlaces_peligrosos(campo, valor):
    assert not Apariencia(DEFECTOS | {campo: valor}).is_valid()


def test_el_tema_se_aplica_en_todas_las_paginas(client):
    guardar("apariencia", VALLADOLID | {"nombre": "Anonimizador municipal", "unidad": "Servicio de Informática",
                                        "soporte": "Extensión 1234", "soporte_enlace": "mailto:soporte@ejemplo.test",
                                        "aviso_acceso": "Uso exclusivo para fines municipales."})  # fmt: skip
    html = client.get("/acceso/").content.decode()
    assert "<title>Acceso – Anonimizador municipal – Ayuntamiento de Valladolid</title>" in html
    assert "Uso exclusivo para fines municipales." in html
    assert "Ayuntamiento de Valladolid · Servicio de Informática" in html
    assert '<a href="mailto:soporte@ejemplo.test">Extensión 1234</a>' in html
    direccion = re.search(r'<link rel="stylesheet" href="(/apariencia/tema\.css\?v=\w+)">', html)[1]
    r = client.get(direccion)
    assert r["Content-Type"] == "text/css; charset=utf-8" and "immutable" in r["Cache-Control"]
    css = r.content.decode()
    assert (
        "--color-marca: #980046;" in css and '--fuente: "Trebuchet MS", "Segoe UI", Arial, sans-serif;' in css
    )
    assert "no-cache" in client.get("/apariencia/tema.css?v=antigua")["Cache-Control"]


def test_al_guardar_cambia_la_direccion_del_tema(client):
    entrar(client, "admin")
    antes = re.search(r"tema\.css\?v=(\w+)", client.get("/").content.decode())[1]
    client.post("/administracion/configuracion/apariencia/", DEFECTOS | {"marca": "#0a4a80"})
    despues = re.search(r"tema\.css\?v=(\w+)", client.get("/").content.decode())[1]
    assert antes != despues
    assert "--color-marca: #0a4a80;" in client.get(f"/apariencia/tema.css?v={despues}").content.decode()
    assert Registro.objects.filter(operacion=Operacion.CAMBIAR_CONFIGURACION).exists()


def test_la_pagina_muestra_los_contrastes_y_permite_restaurar(client):
    guardar("apariencia", {"nombre": "Otro nombre", "marca": "#0a4a80"})
    entrar(client, "admin")
    html = client.get("/administracion/configuracion/apariencia/").content.decode()
    assert "Contraste de los colores guardados" in html and "No cumple" not in html
    client.post("/administracion/configuracion/apariencia/", {"restaurar": "1"})
    assert "<title>Inicio – Anonimizador</title>" in client.get("/").content.decode()


def test_solo_la_administracion_la_cambia(client):
    entrar(client, "usuario")
    assert client.post("/administracion/configuracion/apariencia/", {"restaurar": "1"}).status_code == 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador_y_los_colores_de_valladolid(web, ancho):
    guardar("apariencia", VALLADOLID | {"aviso_acceso": "Uso exclusivo para fines municipales."})
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})
    p.ir("/acceso/")
    revisar(p)
    entrar_en(p, "admin")
    menu(p, "Administración", "Apariencia")
    expect(p.get_by_role("heading", level=1)).to_have_text("Apariencia")
    revisar(p)
    color = p.evaluate("getComputedStyle(document.querySelector('.cabecera')).backgroundColor")
    assert color == "rgb(152, 0, 70)"


@pytest.mark.django_db(transaction=True)
def test_con_navegador_en_modo_oscuro(web):
    guardar("apariencia", VALLADOLID)
    p = web
    p.emulate_media(color_scheme="dark")
    p.ir("/acceso/")
    revisar(p)
    fondo = p.evaluate("getComputedStyle(document.body).backgroundColor")
    assert fondo == "rgb(26, 20, 22)"
    entrar_en(p, "admin")
    revisar(p)
    assert (
        p.evaluate("getComputedStyle(document.querySelector('.cabecera')).backgroundColor")
        == "rgb(78, 16, 54)"
    )
    menu(p, "Administración", "Apariencia")
    revisar(p)
    # Con el sistema en claro, los colores de siempre.
    p.emulate_media(color_scheme="light")
    assert p.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"
