"""Imágenes de un PDF que pueden ser logos, firmas o sellos (#170): extracción y huella perceptiva."""

import io

import pymupdf
import pytest
from PIL import Image, ImageDraw

from motor import graficos
from motor.llm import ErrorLLM


def logo(tamano=(300, 150), color="navy") -> Image.Image:
    img = Image.new("RGB", tamano, "white")
    d = ImageDraw.Draw(img)
    w, h = tamano
    d.ellipse((w * 0.05, h * 0.1, w * 0.45, h * 0.9), fill=color)
    d.rectangle((w * 0.55, h * 0.3, w * 0.95, h * 0.7), fill="orange")
    return img


def png(img: Image.Image, formato="PNG") -> bytes:
    b = io.BytesIO()
    img.save(b, formato)
    return b.getvalue()


def documento(giro=0, paginas=2, escaneada=False) -> bytes:
    doc = pymupdf.open()
    datos = png(logo())
    for _ in range(paginas):
        p = doc.new_page()
        p.insert_image(pymupdf.Rect(50, 40, 200, 115), stream=datos)
        p.insert_text((72, 200), "Texto del documento", fontsize=11)
        if escaneada:
            p.insert_image(p.rect, stream=png(Image.new("RGB", (600, 840), "white")))
        p.set_rotation(giro)
    return doc.tobytes()


@pytest.mark.parametrize("giro", [0, 90])
def test_cada_imagen_una_vez_con_todos_sus_sitios(giro):
    info, imagenes = graficos.imagenes(documento(giro))
    assert info == {"omitidas": 0}
    [img] = imagenes
    assert img["imagen"].startswith("data:image/png;base64,")
    assert img["cajas"] == [[0, 50.0, 40.0, 200.0, 115.0], [1, 50.0, 40.0, 200.0, 115.0]]


def test_no_se_incluyen_las_paginas_escaneadas_ni_lo_diminuto():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=png(Image.new("RGB", (600, 840), "white")))
    p.insert_image(pymupdf.Rect(10, 10, 18, 18), stream=png(logo((16, 16))))
    assert graficos.imagenes(doc.tobytes()) == ({"omitidas": 0}, [])


def test_maximo_de_imagenes(monkeypatch):
    monkeypatch.setattr(graficos, "MAXIMO", 1)
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(pymupdf.Rect(50, 40, 200, 115), stream=png(logo()))
    p.insert_image(pymupdf.Rect(50, 300, 200, 375), stream=png(logo(color="green")))
    info, imagenes = graficos.imagenes(doc.tobytes())
    assert info == {"omitidas": 1} and len(imagenes) == 1


def test_la_huella_reconoce_la_misma_imagen_con_otro_tamano_y_calidad():
    original = graficos.huella(logo())
    reducida = graficos.huella(Image.open(io.BytesIO(png(logo((120, 60)), "JPEG"))))
    otra = graficos.huella(Image.open(io.BytesIO(png(logo().transpose(Image.Transpose.FLIP_LEFT_RIGHT)))))
    assert graficos.distancia(original, reducida) <= graficos.PARECIDO
    assert graficos.distancia(original, otra) > graficos.PARECIDO
    assert graficos.parecida(reducida, [otra, original]) and not graficos.parecida(otra, [original])


def test_la_huella_de_la_pagina_coincide_con_la_del_fichero():
    _info, [img] = graficos.imagenes(documento())
    assert graficos.parecida(graficos.huella(logo()), [img["huella"]])


def test_la_transparencia_se_ve_sobre_blanco():
    transparente = logo().convert("RGBA")
    transparente.putdata([(*p[:3], 0) if p[:3] == (255, 255, 255) else p for p in transparente.getdata()])
    assert graficos.distancia(graficos.huella(transparente), graficos.huella(logo())) <= 2


@pytest.mark.parametrize(
    ("respuesta", "clase"),
    [
        ('{"clase": "logo"}', "logo"),
        ('```json\n{"clase": "Firma"}\n```', "firma"),
        ('{"clase":"sello"}', "sello"),
    ],
)
def test_interpretar_la_clase(respuesta, clase):
    assert graficos.interpretar_clase(respuesta) == clase


@pytest.mark.parametrize("respuesta", ["", "logo", '{"clase": "foto"}', '{"tipo": "logo"}', "[]"])
def test_una_respuesta_no_valida(respuesta):
    with pytest.raises(ErrorLLM):
        graficos.interpretar_clase(respuesta)
