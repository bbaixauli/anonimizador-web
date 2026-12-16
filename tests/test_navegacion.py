"""Menú principal y submenú de la administración, según el rol."""

import re

import pytest
from ayuda_ldap import entrar

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]


def principal(html: str) -> list[tuple[str, bool]]:
    menu = re.search(r'<nav id="menu-principal".*?</nav>', html, re.DOTALL)[0]
    return [
        (t.strip(), bool(a)) for a, t in re.findall(r'<a href="[^"]+"( aria-current="true")?>([^<]+)', menu)
    ]


def submenu(html: str) -> list[tuple[str, bool]]:
    if not (nav := re.search(r'<nav class="submenu".*?</nav>', html, re.DOTALL)):
        return []
    return [(t, bool(a)) for a, t in re.findall(r'<a href="[^"]+"( aria-current="true")?>([^<]+)', nav[0])]


def test_quien_crea_trabajos_ve_las_tareas_y_no_la_administracion(client):
    entrar(client, "usuario")
    assert principal(client.get("/").content.decode()) == [
        ("Anonimizar", True),
        ("Mis trabajos", False),
        ("Mis ajustes", False),
    ]
    assert principal(client.get("/texto/").content.decode())[0] == ("Anonimizar", True)
    assert principal(client.get("/trabajos/").content.decode())[1] == ("Mis trabajos", True)


def test_la_administracion_agrupa_sus_paginas(client):
    entrar(client, "admin")
    inicio = client.get("/").content.decode()
    assert principal(inicio) == [("Inicio", True), ("Administración", False)]
    assert submenu(inicio) == []  # solo dentro de la administración
    html = client.get("/administracion/configuracion/proceso/").content.decode()
    assert principal(html)[-1] == ("Administración", True)
    assert submenu(html) == [("Configuración", True), ("Cuadro de mando", False)]


def test_quien_audita_entra_en_la_auditoria(client):
    entrar(client, "auditor")
    assert (
        'href="/auditoria/"'
        in re.search(r'<nav id="menu-principal".*?</nav>', client.get("/").content.decode(), re.DOTALL)[0]
    )
    assert submenu(client.get("/cuadro/").content.decode()) == [
        ("Auditoría", False),
        ("Cuadro de mando", True),
    ]


def test_el_pie_indica_la_version_y_enlaza_la_declaracion_de_accesibilidad(client):
    html = client.get("/acceso/").content.decode()
    assert re.search(r"versión \d+\.\d+\.\d+", html)
    assert 'href="/accesibilidad/">Declaración de accesibilidad' in html
    assert "menu-principal" not in html  # sin sesión no hay menú
