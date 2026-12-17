"""Ayuda accesible desde la cabecera, siempre en el mismo sitio, con las tareas frecuentes y el canal de soporte
(manual de estilos, §4.1 y §7.5; WCAG 2.2, 3.2.6)."""

import re

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from django.test import Client
from playwright.sync_api import expect

from parametros.valores import guardar

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]

TAREAS = [
    "Anonimizar un texto",
    "Anonimizar un documento",
    "Anonimizar varios documentos a la vez",
    "Revisar lo detectado antes del resultado",
    "Descargar o borrar un resultado",
    "Guardar una configuración para otras veces",
    "Preguntas frecuentes",
    "Si necesitas más ayuda",
]


def cabecera(html: str) -> str:
    return re.search(r'<header class="cabecera">.*?</header>', html, re.DOTALL)[0]


def test_sin_sesion_y_con_las_tareas_frecuentes(client):
    r = client.get("/ayuda/")
    assert r.status_code == 200
    html = r.content.decode()
    for tarea in TAREAS:
        ancla = re.search(rf'<li><a href="#(\w+)">{tarea}</a></li>', html)
        assert ancla, tarea
        assert f'<h2 id="{ancla[1]}">{tarea}</h2>' in html
    assert 'aria-current="page">Ayuda</a>' in cabecera(html)
    assert "servicio de soporte de tu organización" in html


def test_el_canal_de_soporte_de_la_apariencia():
    guardar("apariencia", {"soporte": "Extensión 1234", "soporte_enlace": "mailto:soporte@ejemplo.test"})
    html = Client().get("/ayuda/").content.decode()
    assert (
        'Ponte en contacto con el servicio de soporte: <a href="mailto:soporte@ejemplo.test">Extensión 1234</a>'
        in html
    )
    guardar("apariencia", {"soporte": "Extensión 1234", "soporte_enlace": ""})
    assert "<strong>Extensión 1234</strong>" in Client().get("/ayuda/").content.decode()


@pytest.mark.parametrize("url", ["/acceso/", "/accesibilidad/", "/", "/trabajos/", "/perfiles/"])
def test_en_el_mismo_sitio_en_todas_las_paginas(client, url):
    if url not in ("/acceso/", "/accesibilidad/"):
        entrar(client, "usuario")
    html = cabecera(client.get(url).content.decode())
    sesion = re.search(r'<div class="sesion">(.*?)</div>', html, re.DOTALL)[1]
    # Lo primero de la zona de la sesión, delante del usuario y de «Cerrar sesión».
    assert re.match(r'\s*<a class="enlace-ayuda" href="/ayuda/">Ayuda</a>', sesion), sesion
    if "Cerrar sesión" in sesion:
        assert sesion.index("Ayuda") < sesion.index("Sesión de") < sesion.index("Cerrar sesión")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, ancho):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})
    entrar_en(p, "usuario")
    p.get_by_role("banner").get_by_role("link", name="Ayuda").click()
    expect(p.get_by_role("heading", level=1)).to_have_text("Ayuda")
    indice = p.get_by_role("navigation", name="Tareas frecuentes")
    indice.get_by_role("link", name="Descargar o borrar un resultado").click()
    expect(p.get_by_role("region", name="Descargar o borrar un resultado")).to_be_in_viewport()
    revisar(p)
