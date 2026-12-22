"""Pantalla «Qué datos ocultar» (#172): secciones plegables con resumen, grupos que se marcan enteros y opciones
compactas."""

import re

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.core.files.uploadedfile import SimpleUploadedFile
from playwright.sync_api import expect

from catalogo.infotipos import disponibles
from trabajos.formularios import ConfiguracionDocumento, QueOcultarTexto

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


def pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "D. Juan Pérez Gil, con DNI 99000001H.")
    return doc.tobytes()


def al_paso_de_datos(client) -> str:
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("e.pdf", pdf(), "application/pdf")})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    return f"{base}datos/"


def secciones(form) -> dict[str, dict]:
    return {s["clave"]: s for s in form.secciones()}


def test_las_secciones_y_su_resumen(django_user_model):
    usuario = django_user_model.objects.create(username="ana")
    tipos = disponibles(usuario)
    total = sum(len(t) for _g, t in tipos)
    s = secciones(ConfiguracionDocumento(disponibles=tipos, listas=[("1", "Cargos")]))
    assert list(s) == ["datos", "excepciones", "opciones"]
    assert s["datos"]["resumen"] == f"Marcados: {total} de {total}" and s["datos"]["abierta"]
    assert s["excepciones"]["resumen"] == "Ninguna" and not s["excepciones"]["abierta"]
    assert [c.name for c in s["excepciones"]["campos"]] == ["listas", "excepciones"]
    assert s["opciones"]["titulo"] == "Opciones del resultado"
    assert s["opciones"]["resumen"].startswith("Marcadas: Añadir una capa de texto")  # marcada por defecto

    datos = {
        "infotipos": ["PERSONA", "DNI"],
        "listas": ["1"],
        "excepciones": "Alcaldía\n\nPleno\n",
        "modo_seguro": "on",
    }
    s = secciones(ConfiguracionDocumento(datos, disponibles=tipos, listas=[("1", "Cargos")]))
    assert s["datos"]["resumen"] == f"Marcados: 2 de {total}"
    assert s["excepciones"]["resumen"] == "Listas: 1 · Términos: 2"
    assert (
        s["opciones"]["resumen"]
        == "Marcadas: Modo seguro"  # enviado sin ella, la capa de texto queda sin marcar
    )


def test_una_seccion_con_errores_se_abre(django_user_model):
    usuario = django_user_model.objects.create(username="ana")
    form = ConfiguracionDocumento(
        {"infotipos": ["DNI"], "excepciones": "x" * 20_001}, disponibles=disponibles(usuario)
    )
    assert not form.is_valid()
    s = secciones(form)
    assert s["excepciones"]["error"] and s["excepciones"]["abierta"]
    form = ConfiguracionDocumento({}, disponibles=disponibles(usuario))
    assert not form.is_valid() and secciones(form)["datos"]["error"]


def test_texto_sin_opciones_del_resultado(django_user_model):
    usuario = django_user_model.objects.create(username="ana")
    s = secciones(QueOcultarTexto(disponibles=disponibles(usuario), revision="opcional"))
    assert s["opciones"]["titulo"] == "Opciones" and [c.name for c in s["opciones"]["campos"]] == ["revisar"]
    s = secciones(QueOcultarTexto(disponibles=disponibles(usuario), revision="desactivada"))
    assert list(s) == ["datos", "excepciones"]


def test_la_pagina(client):
    entrar(client, "usuario")
    html = client.get(al_paso_de_datos(client)).content.decode()
    assert re.search(
        r'<details class="seccion seccion-datos seccion-unica" id="seccion-datos"[^>]*\bopen>', html
    )
    excepciones = re.search(r'<details class="seccion seccion-excepciones[^>]*>', html)[0]
    assert " open" not in excepciones and 'data-vacio="Ninguna"' in excepciones
    assert 'data-formato="Marcados: {n} de {total}"' in html
    assert 'name="infotipos"' in html and 'name="excepciones"' in html and 'rows="3"' in html


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, ancho):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})
    entrar_en(p, "usuario")
    menu(p, "Anonimizar", re.compile("^Un texto"))
    p.get_by_label("Texto").fill("D. Juan Pérez Gil, con DNI 99000001H.")
    p.get_by_role("button", name="Continuar").click()
    p.get_by_label("Indicar el tipo de dato", exact=False).first.check()
    p.get_by_role("button", name="Continuar").click()
    expect(p.get_by_role("heading", level=1)).to_have_text("Qué datos ocultar")
    datos = p.locator("#seccion-datos")
    resumen = datos.locator("[data-resumen]")
    total = datos.locator('input[name="infotipos"]').count()
    expect(resumen).to_have_text(f"Marcados: {total} de {total}")
    revisar(p)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # Un grupo entero, con el teclado.
    personas = p.get_by_role("group", name="Personas")
    todos = personas.get_by_role("checkbox", name="Todos (Personas)")
    todos.focus()
    p.keyboard.press("Space")
    expect(personas.get_by_label("Nombres y apellidos")).not_to_be_checked()
    expect(resumen).to_have_text(f"Marcados: {total - 2} de {total}")
    # Un grupo a medias queda en estado intermedio.
    contacto = p.get_by_role("group", name="Contacto")
    contacto.get_by_label("Teléfonos").uncheck()
    assert contacto.get_by_role("checkbox", name="Todos (Contacto)").evaluate("c => c.indeterminate")
    p.get_by_role("button", name="Desmarcar todos").click()
    expect(resumen).to_have_text(f"Marcados: 0 de {total}")
    p.get_by_role("button", name="Marcar todos", exact=True).click()
    expect(resumen).to_have_text(f"Marcados: {total} de {total}")
    expect(todos).to_be_checked()

    # Las excepciones empiezan plegadas; su resumen sigue lo que se escribe.
    excepciones = p.locator("#seccion-excepciones")
    expect(excepciones.get_by_label("Otras excepciones")).to_be_hidden()
    excepciones.locator("summary").click()
    excepciones.get_by_label("Otras excepciones").fill("Alcaldía\nPleno")
    expect(excepciones.locator("[data-resumen]")).to_have_text("Listas: 0 · Términos: 2")
    revisar(p)

    # Se recuerda cómo se dejaron las secciones.
    datos.locator("summary").click()
    expect(datos.get_by_label("Nombres y apellidos")).to_be_hidden()
    p.reload()
    expect(p.locator("#seccion-datos")).not_to_have_attribute("open", "")
    expect(p.locator("#seccion-excepciones")).to_have_attribute("open", "")
