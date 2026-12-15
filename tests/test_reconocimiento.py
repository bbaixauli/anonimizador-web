import shutil

import pymupdf
import pytest
from PIL import Image

from motor import ocr
from motor.aislado import ejecutar
from motor.extraccion import RECONOCIDO, Extraido, extraer
from motor.ocr import Palabra, SinOCR, Tesseract, reconocer
from trabajos.errores import AVISOS

TEXTO = ["Resolución del expediente", "Comparece Ana Ruiz Gómez", "con DNI 12345678H", "en Ávila."]
con_tesseract = pytest.mark.skipif(not shutil.which("tesseract"), reason="sin Tesseract")


def escaneado(giro_contenido=0, giro_pagina=0, ppp=200, texto=TEXTO) -> tuple[bytes, dict[str, pymupdf.Rect]]:
    """PDF con una página que solo es una imagen del texto, y dónde está cada línea en la página."""
    original = pymupdf.open()
    p = original.new_page()
    for i, linea in enumerate(texto):
        p.insert_text((72, 100 + i * 30), linea, fontsize=14)
    cajas = {linea: p.search_for(linea)[0] for linea in texto}
    pix = p.get_pixmap(dpi=ppp)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).rotate(giro_contenido, expand=True)
    doc = pymupdf.open()
    q = doc.new_page(width=img.width * 72 / ppp, height=img.height * 72 / ppp)
    datos = pymupdf.Pixmap(pymupdf.csRGB, img.width, img.height, img.tobytes(), False)
    q.insert_image(q.rect, pixmap=datos)
    q.set_rotation(giro_pagina)
    return doc.tobytes(), cajas


def leer(datos, **kw) -> Extraido:
    e = Extraido(extraer(datos))
    for n in e.necesita_ocr():
        e.anadir_ocr(reconocer(datos, pagina=n, zonas=e.paginas[n]["ocr"], idiomas=["spa"], **kw))
    return e


def zonas(e, valor):
    i = e.texto.index(valor)
    return e.zonas(i, i + len(valor))


@con_tesseract
@pytest.mark.parametrize(("contenido", "pagina"), [(0, 0), (0, 90), (90, 0), (180, 0)])
def test_lee_y_situa_cada_palabra(contenido, pagina):
    datos, cajas = escaneado(contenido, pagina)
    e = leer(datos)
    assert e.paginas[0]["tipo"] == "escaneada"
    assert "Ana Ruiz Gómez" in e.texto and "12345678H" in e.texto
    assert e.paginas[0]["confianza_ocr"] > 80
    [z] = zonas(e, "12345678H")
    assert z.origen == RECONOCIDO and z.pagina == 0
    if contenido == 0:  # sin girar el contenido, la caja coincide con la del texto original
        esperada = pymupdf.Rect(cajas["con DNI 12345678H"])
        assert pymupdf.Rect(z.caja).intersects(esperada)
        assert z.caja[0] > esperada.x0 + 40  # solo el número, no la línea entera


@con_tesseract
def test_tachar_las_zonas_tapa_el_dato():
    datos, _ = escaneado()
    e = leer(datos)
    doc = pymupdf.open(stream=datos)
    for z in zonas(e, "12345678H"):
        doc[0].add_redact_annot(z.caja, fill=(0, 0, 0))
    doc[0].apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS)
    assert "12345678H" not in leer(doc.tobytes()).texto
    assert "Ana Ruiz" in leer(doc.tobytes()).texto


@con_tesseract
def test_en_el_proceso_aislado():
    datos, _ = escaneado()
    r = ejecutar(
        "motor.ocr:reconocer",
        datos,
        memoria_mb=1024,
        segundos=60,
        pagina=0,
        zonas=[[0, 0, 595, 842]],
        idiomas=["spa"],
    )
    assert any(p[0] == "12345678H" for p in r["palabras"])


@con_tesseract
def test_un_idioma_no_instalado_no_impide_leer():
    datos, _ = escaneado()
    r = reconocer(datos, pagina=0, zonas=[[0, 0, 595, 842]], idiomas=["spa", "xxx"])
    assert any(p[0] == "12345678H" for p in r["palabras"])


def test_sin_tesseract_no_se_lee(monkeypatch):
    monkeypatch.setattr(ocr.shutil, "which", lambda _: None)
    with pytest.raises(SinOCR):
        Tesseract()


# --- Proveedores


class Fijo:
    """Proveedor de prueba: siempre lee lo mismo, en la esquina de la imagen."""

    def orientacion(self, imagen):
        return 0

    def leer(self, imagen, idiomas, modo=3):
        return [Palabra("Ana", (0, 0, 100, 50), 40.0, 1), Palabra("Ruiz", (110, 0, 200, 50), 50.0, 1)]


def test_el_proveedor_se_puede_cambiar(monkeypatch):
    monkeypatch.setitem(ocr.PROVEEDORES, "fijo", Fijo)
    datos, _ = escaneado()
    r = reconocer(
        datos, pagina=0, zonas=[[100, 400, 400, 700]], idiomas=["spa"], resolucion=72, proveedor="fijo"
    )
    assert r["palabras"] == [["Ana", 100, 400, 200, 450, 40.0, 1], ["Ruiz", 210, 400, 300, 450, 50.0, 1]]
    assert r["confianza"] == pytest.approx((40 * 3 + 50 * 4) / 7, abs=0.1)


def test_poca_confianza_genera_un_aviso(monkeypatch):
    monkeypatch.setitem(ocr.PROVEEDORES, "fijo", Fijo)
    datos, _ = escaneado()
    e = leer(datos, resolucion=72, proveedor="fijo")
    assert e.texto == "Ana Ruiz"
    assert e.dudosas(70) == [0] and e.dudosas(40) == []
    assert "ocr_baja_confianza" in AVISOS


def test_el_texto_leido_va_detras_del_que_ya_habia(monkeypatch):
    monkeypatch.setitem(ocr.PROVEEDORES, "fijo", Fijo)
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 60), "Informe con una imagen adjunta que contiene datos.")
    datos_img, _ = escaneado()
    p.show_pdf_page(pymupdf.Rect(50, 300, 350, 724), pymupdf.open(stream=datos_img), 0)
    datos = doc.tobytes()
    e = leer(datos, resolucion=72, proveedor="fijo")
    assert e.paginas[0]["tipo"] == "mixta"
    assert e.texto == "Informe con una imagen adjunta que contiene datos.\n\nAna Ruiz"
    assert [z.origen for z in zonas(e, "Ana Ruiz")] == [RECONOCIDO]


def test_solo_se_ajusta_el_contraste_de_una_imagen_desvaida():
    import numpy as np

    rayas = np.repeat(np.array([0, 255] * 10, np.uint8), 5)[:, None].repeat(100, 1)  # bandas horizontales
    nitida = Image.fromarray(rayas)
    desvaida = Image.fromarray((150 + rayas * (60 / 255)).astype(np.uint8))
    assert np.array_equal(np.asarray(ocr.corregir(nitida, Fijo()).img), rayas)
    tonos = np.asarray(ocr.corregir(desvaida, Fijo()).img)
    assert tonos.min() < 20 and tonos.max() > 235


def test_ampliar_conserva_las_coordenadas():
    img = Image.new("L", (100, 50), 255)
    c = ocr.corregir(img, Fijo(), escala=3)
    assert c.img.size == (300, 150)
    assert c.al_original(150, 75) == pytest.approx((50, 25))
