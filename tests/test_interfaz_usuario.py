"""Interfaz de quien anonimiza: tarjetas en el inicio y una explicación en cada paso del asistente."""

import re

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from playwright.sync_api import expect

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]


def tarjetas(html: str) -> list[tuple[str, str]]:
    return re.findall(r'class="tarjeta-accion"[^>]*href="([^"]+)">\s*<span class="titulo"[^>]*>([^<]+)', html)


def entradilla(html: str) -> str:
    return re.search(r'<p class="entradilla">([^<]+)</p>', html)[1]


def test_el_inicio_ofrece_una_tarjeta_por_tarea_y_explica_el_proceso(client):
    entrar(client, "usuario")
    html = client.get("/").content.decode()
    assert tarjetas(html) == [
        ("/texto/", "Un texto"),
        ("/documento/", "Un documento"),
        ("/lote/", "Varios documentos"),
    ]
    assert "Cómo funciona" in html
    assert len(re.findall(r"<li><span class=\"titulo\">", html)) == 4


def test_quien_no_crea_trabajos_no_ve_las_tarjetas(client):
    entrar(client, "auditor")
    html = client.get("/").content.decode()
    assert tarjetas(html) == []
    assert "Cómo funciona" not in html
    assert "Consultar la auditoría" in html


@pytest.mark.parametrize(
    ("url", "empieza"),
    [
        ("/texto/", "Pega o escribe el texto"),
        ("/documento/", "Sube el documento"),
        ("/lote/", "Sube todos los documentos"),
    ],
)
def test_cada_asistente_explica_su_primer_paso(client, url, empieza):
    entrar(client, "usuario")
    assert entradilla(client.get(url).content.decode()).startswith(empieza)


def test_los_pasos_siguientes_tambien_se_explican(client):
    entrar(client, "usuario")
    r = client.post("/texto/", {"texto": "Texto de prueba sin datos."})
    modo = client.get(r.url).content.decode()
    assert entradilla(modo).startswith("Elige qué aparecerá en lugar de cada dato personal.")
    r = client.post(r.url, {"modo": "anonimizar:enmascarar:asteriscos"})
    assert entradilla(client.get(r.url).content.decode()).startswith("Marca los tipos de dato")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, ancho):
    p = web
    p.set_viewport_size({"width": ancho, "height": 900})
    entrar_en(p, "usuario")
    revisar(p)
    p.get_by_role("link", name=re.compile("^Un texto")).click()
    p.get_by_label("Texto").fill("Texto de prueba sin datos.")
    p.get_by_role("button", name="Continuar").click()
    expect(p.get_by_role("heading", level=1)).to_have_text("Cómo ocultar los datos")
    # La opción entera se puede pulsar, no solo el círculo.
    opcion = p.get_by_label("Tachar con una barra negra")
    p.locator("label", has=opcion).click(position={"x": 400 if ancho > 600 else 200, "y": 10})
    expect(opcion).to_be_checked()
    revisar(p)
    p.ir("/documento/")
    revisar(p)
