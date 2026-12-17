"""Tablas de datos: 25 filas por defecto, tamaño de página, «Mostrando…» y ordenación (manual de estilos, §4.5)."""

import re

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from playwright.sync_api import expect

from catalogo.models import InfotipoPropio
from nucleo.tablas import Columna, Tabla
from trabajos.models import Trabajo

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]

COLUMNAS = [Columna("Número", lambda n: n, numero=True, clave="n"), Columna("Acciones", oculta=True)]


def tabla(url: str, filas=range(1, 313)) -> Tabla:
    return Tabla(RequestFactory().get(url), list(filas), COLUMNAS, "n")


def test_por_defecto_25_filas_y_los_enlaces_conservan_los_filtros():
    t = tabla("/?estado=hechos&pagina=2")
    assert list(t.pagina) == list(range(26, 51))
    assert (t.pagina.start_index(), t.pagina.end_index(), t.pagina.paginator.count) == (26, 50, 312)
    assert t.siguiente == "?estado=hechos&pagina=3"
    assert t.anterior == "?estado=hechos&pagina=1"
    # Cambiar el orden o el tamaño vuelve a la primera página.
    assert t.cabeceras[0]["url"] == "?estado=hechos&orden=-n"
    assert t.url(tamano=50) == "?estado=hechos&tamano=50"
    assert t.ocultos == [("estado", "hechos")]


def test_solo_los_tamanos_previstos():
    assert tabla("/?tamano=100").tamano == 100
    assert tabla("/?tamano=7").tamano == 25
    assert tabla("/?tamano=x").tamano == 25


def test_orden_y_aria_sort():
    t = tabla("/?orden=-n")
    assert list(t.pagina)[:3] == [312, 311, 310]
    numero, acciones = t.cabeceras
    assert (numero["sentido"], numero["url"]) == ("descending", "?orden=n")
    assert numero["accion"] == "ordenar de menor a mayor"
    assert (acciones["url"], acciones["sentido"], acciones["oculta"]) == ("", "", True)
    assert tabla("/?orden=desconocido").orden == "n"  # un orden que no existe se ignora


def test_paginas_con_huecos():
    assert tabla("/?pagina=7").paginas == [1, None, 5, 6, 7, 8, 9, None, 13]
    assert tabla("/").paginas == [1, 2, 3, None, 13]
    assert tabla("/", range(5)).paginas == [1]


def test_los_listados_ordenan_por_columnas(client):
    entrar(client, "usuario")
    yo = get_user_model().objects.get(username="usuario")
    for nombre, etiqueta in (("Beta", "B"), ("alfa", "A"), ("Gamma", "C")):
        InfotipoPropio.objects.create(propietario=yo, nombre=nombre, etiqueta=etiqueta)
    html = client.get("/tipos-de-dato/").content.decode()
    assert re.findall(r'<th scope="row">([^<]+)', html) == ["alfa", "Beta", "Gamma"]
    assert '<th scope="col" aria-sort="ascending"><a class="ordenar" href="?orden=-nombre">Nombre' in html
    assert '<span class="oculto">Acciones</span>' in html
    html = client.get("/tipos-de-dato/?orden=-etiqueta").content.decode()
    assert re.findall(r'<th scope="row">([^<]+)', html) == ["Gamma", "Beta", "alfa"]


def test_mis_trabajos_por_documentos(client):
    entrar(client, "usuario")
    yo = get_user_model().objects.get(username="usuario")
    for n in (2, 0, 1):
        t = Trabajo.objects.create(propietario=yo, tipo="lote")
        for i in range(n):
            t.documentos.create(orden=i + 1)
    html = client.get("/trabajos/?orden=-documentos").content.decode()
    assert re.findall(r'<td class="numero">(\d+)</td>', html) == ["2", "1", "0"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, ancho):
    p = web
    p.set_viewport_size({"width": ancho, "height": 900})
    entrar_en(p, "usuario")
    yo = get_user_model().objects.get(username="usuario")
    for _ in range(30):
        Trabajo.objects.create(propietario=yo, tipo="texto")
    menu(p, "Mis trabajos")
    expect(p.get_by_text("Mostrando 1–25 de 30")).to_be_visible()
    revisar(p)
    p.get_by_role("link", name="2", exact=False).filter(has_text=re.compile(r"^\s*(Página\s*)?2$")).click()
    expect(p.get_by_text("Mostrando 26–30 de 30")).to_be_visible()
    p.get_by_label("Filas por página").select_option("10")
    p.get_by_role("button", name="Mostrar").click()
    expect(p.get_by_text("Mostrando 1–10 de 30")).to_be_visible()
    p.get_by_role("link", name=re.compile("^Estado")).click()
    expect(p.get_by_role("columnheader", name=re.compile("^Estado"))).to_have_attribute(
        "aria-sort", "ascending"
    )
    revisar(p)
