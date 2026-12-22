"""Imágenes de un PDF que pueden ser logos, firmas o sellos (#170): extracción y huella perceptiva."""

import base64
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
    assert info == {"omitidas": 0, "escaneadas": []}
    [img] = imagenes
    assert img["imagen"].startswith("data:image/png;base64,")
    assert img["cajas"] == [[0, 50.0, 40.0, 200.0, 115.0], [1, 50.0, 40.0, 200.0, 115.0]]


def test_no_se_incluyen_las_paginas_escaneadas_ni_lo_diminuto():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=png(Image.new("RGB", (600, 840), "white")))
    p.insert_image(pymupdf.Rect(10, 10, 18, 18), stream=png(logo((16, 16))))
    assert graficos.imagenes(doc.tobytes()) == ({"omitidas": 0, "escaneadas": [0]}, [])


def test_maximo_de_imagenes(monkeypatch):
    monkeypatch.setattr(graficos, "MAXIMO", 1)
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(pymupdf.Rect(50, 40, 200, 115), stream=png(logo()))
    p.insert_image(pymupdf.Rect(50, 300, 200, 375), stream=png(logo(color="green")))
    info, imagenes = graficos.imagenes(doc.tobytes())
    assert info == {"omitidas": 1, "escaneadas": []} and len(imagenes) == 1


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


# --- Páginas escaneadas

TRAZO = (300, 620, 480, 700)  # en puntos de la página sin girar (A4, 595 × 842)


def escaneada(giro=0, color="black") -> bytes:
    """Una página escaneada a 100 ppp con una rúbrica en `TRAZO` y un renglón de texto."""
    escala = 100 / 72
    img = Image.new("RGB", (int(595 * escala), int(842 * escala)), "white")
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = (v * escala for v in TRAZO)
    puntos = [(x0, y1 - 10), (x0 + (x1 - x0) * 0.3, y0), (x0 + (x1 - x0) * 0.6, y1), (x1, y0 + 10)]
    d.line(puntos, fill=color, width=5)
    d.rectangle((72 * escala, 100 * escala, 400 * escala, 112 * escala), fill="black")
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=png(img))
    p.set_rotation(giro)
    return doc.tobytes()


def en_milesimas(caja, giro) -> list[float]:
    """La caja de la página sin girar, en milésimas de la página como se ve."""
    doc = pymupdf.open(stream=escaneada(giro))
    p = doc[0]
    r = pymupdf.Rect(caja) * p.rotation_matrix
    return [
        r.x0 / p.rect.width * 1000,
        r.y0 / p.rect.height * 1000,
        r.x1 / p.rect.width * 1000,
        r.y1 / p.rect.height * 1000,
    ]


def contiene(a, b, tolerancia=1.5) -> bool:
    return (
        a[0] <= b[0] + tolerancia
        and a[1] <= b[1] + tolerancia
        and b[2] <= a[2] + tolerancia
        and b[3] <= a[3] + tolerancia
    )


@pytest.mark.parametrize("giro", [0, 90])
def test_la_caja_del_modelo_se_ajusta_a_la_tinta(giro):
    # El modelo solo ve el centro de la rúbrica.
    x0, y0, x1, y1 = TRAZO
    aproximada = (x0 + 40, y0 + 15, x1 - 40, y1 - 15)
    [r] = graficos.ajustar(escaneada(giro), pagina=0, cajas=[en_milesimas(aproximada, giro)])
    assert contiene(r["caja"], TRAZO), r["caja"]
    # Con margen, pero sin llegar al renglón de texto ni ocupar media página.
    assert r["caja"][1] > 120 and r["caja"][2] - r["caja"][0] < 260
    assert len(r["huella"]) == 16


def test_un_sello_de_color_tambien_es_tinta():
    x0, y0, x1, y1 = TRAZO
    [r] = graficos.ajustar(
        escaneada(color=(40, 70, 200)),
        pagina=0,
        cajas=[en_milesimas((x0 + 50, y0 + 20, x1 - 50, y1 - 20), 0)],
    )
    assert contiene(r["caja"], TRAZO)


def test_sin_tinta_se_usa_la_caja_del_modelo_con_margen():
    [r] = graficos.ajustar(escaneada(), pagina=0, cajas=[en_milesimas((100, 300, 200, 350), 0)])
    assert contiene(r["caja"], (100, 300, 200, 350)) and r["caja"][2] - r["caja"][0] < 115


def test_una_caja_no_valida_se_descarta():
    assert graficos.ajustar(escaneada(), pagina=0, cajas=[[500, 500, 400, 600], [0, 0, 1200, 10]]) == [
        None,
        None,
    ]


def test_la_pagina_se_envia_como_se_ve():
    d = graficos.pagina(escaneada(90), pagina=0)
    img = Image.open(io.BytesIO(base64.b64decode(d["imagen"].split(",", 1)[1])))
    assert img.width > img.height and max(img.size) == graficos.LADO_PAGINA


@pytest.mark.parametrize(
    ("respuesta", "esperado"),
    [
        ('{"elementos": []}', []),
        ('{"elementos": [{"clase": "Firma", "caja": [1, 2, 3, 4]}]}', [("firma", [1.0, 2.0, 3.0, 4.0])]),
        ('{"elementos": [{"clase": "foto", "caja": [1, 2, 3, 4]}]}', []),
    ],
)
def test_interpretar_los_elementos(respuesta, esperado):
    assert graficos.interpretar_elementos(respuesta) == esperado


@pytest.mark.parametrize(
    "respuesta",
    [
        '{"elementos": [{"clase": "firma", "caja": [1, 2, 3]}]}',
        '{"elementos": [{"clase": "firma", "caja": [1, 2, 3, true]}]}',
        '{"elementos": "no"}',
        "{}",
    ],
)
def test_elementos_no_validos(respuesta):
    with pytest.raises(ErrorLLM):
        graficos.interpretar_elementos(respuesta)


def test_junto_a_un_parrafo_no_crece_sin_limite():
    """Un bloque de texto pegado a la firma no se tapa entero: la caja crece como mucho `LIMITE` por cada lado."""
    escala = 100 / 72
    img = Image.new("RGB", (int(595 * escala), int(842 * escala)), "white")
    d = ImageDraw.Draw(img)
    for i in range(40):  # renglones cada 14 puntos, de arriba abajo
        y = (60 + 14 * i) * escala
        d.rectangle((60 * escala, y, 540 * escala, y + 6 * escala), fill="black")
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=png(img))
    [r] = graficos.ajustar(doc.tobytes(), pagina=0, cajas=[en_milesimas((300, 400, 400, 450), 0)])
    x0, y0, x1, y1 = r["caja"]
    assert x1 - x0 <= 100 * (1 + 2 * graficos.LIMITE) + 2 * graficos.MARGEN + 2
    assert y1 - y0 <= 50 * (1 + 2 * graficos.LIMITE) + 2 * graficos.MARGEN + 2
