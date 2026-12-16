"""Logotipo y favicon de la apariencia: solo imágenes, limpias, y servidas sin poder ejecutar nada."""

import io
import re

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from playwright.sync_api import expect

from auditoria.models import Operacion, Registro
from parametros.imagenes import validar
from parametros.models import Imagen

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]

SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40">'
    b'<rect width="120" height="40" fill="#ffffff"/><path d="M10 10h20v20H10z" fill="#980046"/></svg>'
)


def png(formato="PNG", **guardar) -> bytes:
    salida = io.BytesIO()
    img = Image.new("RGB", (64, 32), "#980046")
    img.save(salida, formato, **guardar)
    return salida.getvalue()


def test_png_y_webp_se_vuelven_a_codificar_sin_metadatos():
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Autor", "Persona de prueba")
    tipo, datos = validar(png(pnginfo=info))
    assert tipo == "image/png" and b"Persona de prueba" not in datos
    assert Image.open(io.BytesIO(datos)).size == (64, 32)
    assert validar(png("WEBP"))[0] == "image/webp"


@pytest.mark.parametrize(
    ("datos", "motivo"),
    [
        (b"GIF89a" + b"\0" * 20, "formato SVG, PNG o WebP"),
        (png("JPEG"), "formato SVG, PNG o WebP"),
        (b"\x89PNG\r\n\x1a\n" + b"roto", "No se puede leer"),
        (b"<svg><sin cerrar", "no es un documento XML"),
        (b'<?xml version="1.0"?><html><svg/></html>', "no es un SVG"),
        (SVG + b" " * 210_000, "más de 200 KB"),
    ],
)
def test_lo_que_no_es_una_imagen_valida_se_rechaza(datos, motivo):
    with pytest.raises(ValidationError, match=motivo):
        validar(datos)


def test_un_svg_queda_sin_codigo_ni_referencias_externas():
    peligroso = b"""<?xml version="1.0"?>
<!DOCTYPE svg [<!ENTITY secreto SYSTEM "file:///etc/passwd">]>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10"
     onload="alert(1)">
  <script>alert(2)</script>
  <foreignObject><body xmlns="http://www.w3.org/1999/xhtml"><script>alert(3)</script></body></foreignObject>
  <style>@import url(https://ejemplo.test/x.css); .a { fill: red }</style>
  <style>.b { fill: url(#degradado) }</style>
  <a href="javascript:alert(4)"><rect width="5" height="5"/></a>
  <image href="https://ejemplo.test/rastreo.png" width="1" height="1"/>
  <use xlink:href="https://ejemplo.test/fuera.svg#x"/>
  <use href="#interno"/>
  <path id="interno" d="M0 0h10v10z" style="fill: url(https://ejemplo.test/p)" onclick="alert(5)"/>
  <text>&secreto;</text>
</svg>"""
    tipo, datos = validar(peligroso)
    texto = datos.decode()
    assert tipo == "image/svg+xml"
    for resto in ("alert", "script", "foreignObject", "@import", "ejemplo.test", "javascript", "secreto",
                  "passwd", "ENTITY", "onload", "onclick", "<a ", "<image"):  # fmt: skip
        assert resto not in texto, resto
    assert 'd="M0 0h10v10z"' in texto and 'href="#interno"' in texto and "url(#degradado)" in texto


def test_subir_mostrar_y_quitar_el_logotipo(client):
    from parametros.valores import guardar

    guardar("apariencia", {"organizacion": "Organización de prueba"})
    entrar(client, "admin")
    r = client.post(
        "/administracion/apariencia/logo/",
        {"imagen": SimpleUploadedFile("logo.svg", SVG, "image/svg+xml")},
        follow=True,
    )
    assert "Se ha guardado la imagen." in r.content.decode()
    html = client.get("/").content.decode()
    direccion = re.search(r'<img src="(/apariencia/logo\?v=\w+)" alt="Organización de prueba">', html)[1]
    r = client.get(direccion)
    assert r["Content-Type"] == "image/svg+xml" and r["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in r["Content-Security-Policy"] and "default-src 'none'" in r["Content-Security-Policy"]
    assert "immutable" in r["Cache-Control"]
    assert Registro.objects.filter(
        operacion=Operacion.CAMBIAR_CONFIGURACION, detalle__parametros=["apariencia.logo"]
    ).exists()

    client.post("/administracion/apariencia/logo/", {"quitar": "1"})
    assert not Imagen.objects.exists()
    assert "/apariencia/logo" not in client.get("/").content.decode()
    assert client.get("/apariencia/logo").status_code == 404


def test_el_favicon(client):
    entrar(client, "admin")
    client.post(
        "/administracion/apariencia/favicon/", {"imagen": SimpleUploadedFile("f.png", png(), "image/png")}
    )
    assert re.search(r'<link rel="icon" href="/apariencia/favicon\?v=\w+">', client.get("/").content.decode())


def test_una_imagen_no_valida_se_explica_y_no_se_guarda(client):
    entrar(client, "admin")
    r = client.post(
        "/administracion/apariencia/logo/",
        {"imagen": SimpleUploadedFile("logo.png", b"no es una imagen", "image/png")},
        follow=True,
    )
    assert "La imagen debe estar en formato SVG, PNG o WebP." in r.content.decode()
    assert not Imagen.objects.exists()


def test_solo_la_administracion_sube_imagenes(client):
    entrar(client, "usuario")
    r = client.post("/administracion/apariencia/logo/", {"imagen": SimpleUploadedFile("l.svg", SVG)})
    assert r.status_code == 403 and not Imagen.objects.exists()
    assert client.get("/apariencia/otra").status_code == 404


@pytest.mark.django_db(transaction=True)
def test_con_navegador(web, tmp_path):
    # Un logotipo genérico en negativo: un símbolo y un texto blancos.
    logo = tmp_path / "logo.svg"
    logo.write_bytes(
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 40"><circle cx="20" cy="20" r="16" '
        b'fill="none" stroke="#ffffff" stroke-width="4"/><text x="44" y="27" font-size="16" '
        b'font-family="sans-serif" fill="#ffffff">Organizacion</text></svg>'
    )
    p = web
    entrar_en(p, "admin")
    menu(p, "Administración", "Apariencia")
    p.get_by_label("Imagen").first.set_input_files(logo)
    p.get_by_role("button", name="Subir la imagen").first.click()
    expect(p.get_by_role("status").filter(has_text="Se ha guardado")).to_be_visible()
    expect(p.get_by_role("img", name="Logotipo actual")).to_be_visible()
    revisar(p)
    p.wait_for_load_state("networkidle")
    p.screenshot(
        path="/tmp/claude-1000/-home-bruno-desarrollo-anonimizador-web-anonimizador-web/9afeccfe-6700-4227-8737-7312b608848f/scratchpad/capturas/logo.png",
        caret="initial",
    )
