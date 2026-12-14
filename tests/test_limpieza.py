"""Casos que el corpus no cubre y comprobaciones que no dependen del inspector."""

import io
import json

import numpy as np
import pikepdf
import pymupdf
import pytest
from PIL import Image

from evaluacion.corpus.__main__ import generar
from evaluacion.limpieza.__main__ import medir_pixeles, medir_texto, positivas, tapar
from evaluacion.limpieza.buscar import Unidad, buscar, buscar_en_columnas, comprobar_ocr, contiene
from evaluacion.limpieza.inspector import inspeccionar
from evaluacion.limpieza.limpieza import Dato, ErrorLimpieza, Zona, limpiar, modo_seguro


def sin_ocr() -> str:
    try:
        comprobar_ocr()
    except RuntimeError as e:
        return str(e)
    return ""


pytestmark = pytest.mark.skipif(bool(sin_ocr()), reason=sin_ocr() or "OCR disponible")

NOMBRE, TOKEN = "Ana Ruiz Gil", "[PER_1]"


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    destino = tmp_path_factory.mktemp("corpus")
    return destino, generar(destino, semilla=5, variantes=3)


def pdf_con(*textos, preparar=None, **kw):
    """PDF de una página con textos en las posiciones dadas."""
    d = pymupdf.open()
    p = d.new_page(width=400, height=300)
    for punto, texto in textos:
        p.insert_text(punto, texto, fontsize=11, **kw)
    if preparar:
        preparar(d)
    return d.tobytes()


def texto(b):
    with pymupdf.open(stream=b) as d:
        return "\n".join(p.get_text() for p in d)


def gris(b, dpi=72, pagina=0):
    with pymupdf.open(stream=b) as d:
        x = d[pagina].get_pixmap(dpi=dpi, colorspace="gray")
        return np.frombuffer(x.samples, np.uint8).reshape(x.height, x.stride)[:, : x.width].astype(int)


# --- Corpus


def test_ninguna_trampa_conserva_el_dato(corpus):
    destino, indice = corpus
    for t in indice["trampas"]:
        valores = list(dict.fromkeys([a["valor"] for a in t["anotaciones"]] + t["ocultos"]))
        original = (destino / t["pdf"]).read_bytes()
        assert inspeccionar(original, t["ocultos"], visual=False), t["id"]
        limpio, _ = limpiar(original, [Dato(v, "[X]") for v in valores])
        assert not inspeccionar(limpio, valores), t["id"]
        assert "CERTIFICADO DE EMPADRONAMIENTO" in texto(limpio)


def test_las_imagenes_trampa_quedan_sin_el_texto(corpus):
    """Se mira directamente la tinta: no depende de que el OCR lea bien."""
    destino, indice = corpus
    for t in (
        t for t in indice["trampas"] if t["id"] in ("imagen_pixeles", "imagen_recortada", "imagen_en_linea")
    ):
        valores = [Dato(v) for v in t["ocultos"]]
        with pikepdf.open(io.BytesIO(limpiar((destino / t["pdf"]).read_bytes(), valores)[0])) as pdf:
            (obj,) = [
                o for o in pdf.objects if isinstance(o, pikepdf.Stream) and o.get("/Subtype") == "/Image"
            ]
            px = np.array(pikepdf.PdfImage(obj).as_pil_image().convert("L"))
        if t["id"] == "imagen_recortada":
            px = px[len(px) // 2 :]
        # Lo tapado es negro uniforme. El texto dejaría muchos cambios entre píxeles contiguos de cada fila.
        assert (np.abs(np.diff(px.astype(int), axis=1)) > 100).sum(1).max() <= 6, t["id"]


def test_una_errata_del_ocr_no_deja_el_dato_en_la_imagen(monkeypatch):
    """El OCR pierde la letra final del DNI y la deja fuera de la caja de la palabra."""
    img = Image.new("RGB", (400, 100), "white")
    img.paste("gray", (100, 40, 190, 60))  # el DNI: las cifras hasta x=180 y la letra después
    b = io.BytesIO()
    img.save(b, "PNG")
    original = pdf_con(preparar=lambda d: d[0].insert_image((0, 0, 400, 100), stream=b.getvalue()))
    leido = [Unidad("99413482", ((100, 40), (180, 40), (180, 60), (100, 60)))]
    monkeypatch.setattr("evaluacion.limpieza.limpieza.ocr", lambda *_: leido)
    monkeypatch.setattr("evaluacion.limpieza.inspector.ocr", lambda *_: leido)

    assert inspeccionar(original, ["99413482F"])["imágenes"] == {"99413482F"}
    assert "imágenes" not in inspeccionar(original, ["11113482F"])
    with pymupdf.open(stream=limpiar(original, [Dato("99413482F")])[0]) as d:
        pix = d[0].get_pixmap()
    px = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:100]
    assert px[42:58, 102:188].max() < 20
    assert px[:30].min() > 250 and px[:, 230:].min() > 250


def test_los_documentos_pierden_los_datos_y_nada_mas(corpus):
    destino, indice = corpus
    for d in (d for d in indice["documentos"] if "calidad" not in d):
        ficha = json.loads((destino / d["anotaciones"]).read_text(encoding="utf-8"))
        original = (destino / d["pdf"]).read_bytes()
        valores = list(dict.fromkeys(a["valor"] for a in positivas(ficha)))
        limpio, _ = limpiar(original, [Dato(v) for v in valores])
        assert medir_texto(original, limpio, ficha) == (0, 0), d["id"]


def test_los_escaneados_pierden_las_zonas_y_nada_mas(corpus):
    destino, indice = corpus
    for d in (d for d in indice["documentos"] if "calidad" in d and d["tipo"] == "contrato"):
        ficha = json.loads((destino / d["anotaciones"]).read_text(encoding="utf-8"))
        original = (destino / d["pdf"]).read_bytes()
        zonas = [
            Zona(z["pagina"], tuple(map(tuple, z["cuad"]))) for a in positivas(ficha) for z in a["zonas"]
        ]
        mal, alterada = medir_pixeles(original, limpiar(original, [], zonas)[0], ficha)
        assert mal == 0 and alterada < 0.01, d["id"]


def test_las_medidas_detectan_un_documento_sin_limpiar(corpus):
    destino, indice = corpus
    for id in ("contrato-01", "contrato-01__inclinado"):
        d = next(d for d in indice["documentos"] if d["id"] == id)
        ficha = json.loads((destino / d["anotaciones"]).read_text(encoding="utf-8"))
        original = (destino / d["pdf"]).read_bytes()
        if "calidad" not in d:
            assert medir_texto(original, original, ficha)[0] > 100
            continue
        zonas = [z for a in positivas(ficha) for z in a["zonas"]]
        assert medir_pixeles(original, original, ficha) == (len(zonas), 0)
        borrado = [Zona(0, ((50, 50), (545, 50), (545, 790), (50, 790)))]
        assert medir_pixeles(original, limpiar(original, [], borrado)[0], ficha)[1] > 0.3


def test_el_inspector_detecta_un_texto_solo_tapado(corpus):
    destino, indice = corpus
    t = indice["trampas"][0]
    valores = [a["valor"] for a in t["anotaciones"]]
    assert inspeccionar(
        tapar((destino / t["pdf"]).read_bytes(), [Dato(v) for v in valores]), valores, visual=False
    )


# --- Sustitución


def test_el_sustituto_cabe_en_el_hueco_y_no_mueve_el_resto():
    original = pdf_con(((50, 100), f"Firma {NOMBRE}, vecina"))
    limpio, inf = limpiar(original, [Dato(NOMBRE, TOKEN)])
    assert TOKEN in texto(limpio) and "vecina" in texto(limpio) and not inf.avisos
    with pymupdf.open(stream=original) as a, pymupdf.open(stream=limpio) as b:
        assert abs(a[0].search_for("vecina")[0].x0 - b[0].search_for("vecina")[0].x0) < 0.1
        assert b[0].search_for(TOKEN)[0].x1 < b[0].search_for(", vecina")[0].x0 + 0.5


def test_un_sustituto_ilegible_genera_un_aviso():
    _, inf = limpiar(pdf_con(((50, 100), "Vive en Ea")), [Dato("Ea", "[LUGAR_MUY_LARGO_1]")])
    assert inf.avisos


def test_un_valor_contenido_en_otro_no_se_sustituye_dos_veces():
    limpio, _ = limpiar(pdf_con(((50, 100), NOMBRE)), [Dato("Ana", "[B]"), Dato(NOMBRE, "[A]")])
    assert texto(limpio).split() == ["[A]"]


@pytest.mark.parametrize("giro", [90, 180, 270])
def test_texto_girado(giro):
    original = pdf_con(((200, 150), f"De {NOMBRE} y más"), rotate=giro)
    limpio, _ = limpiar(original, [Dato(NOMBRE, TOKEN)])
    assert "Ruiz" not in texto(limpio) and TOKEN in texto(limpio) and "y más" in texto(limpio)
    with pymupdf.open(stream=limpio) as d, pymupdf.open(stream=original) as o:
        assert d[0].search_for(TOKEN)[0] in o[0].search_for(NOMBRE)[0] + (-2, -2, 2, 2)


def test_lo_oculto_se_elimina_sin_escribir_un_sustituto_visible():
    original = pdf_con(
        ((50, 100), "Visible"), preparar=lambda d: d[0].insert_text((50, 200), NOMBRE, render_mode=3)
    )
    limpio, _ = limpiar(original, [Dato(NOMBRE, TOKEN)])
    assert texto(limpio).split() == ["Visible"]


# --- Geometría de la página


def con_caja_desplazada(d):
    d.xref_set_key(d[0].xref, "MediaBox", "[-100 -50 300 250]")


def con_recorte_y_giro(d):
    d[0].set_cropbox(pymupdf.Rect(20, 30, 380, 280))
    d[0].set_rotation(90)


def con_todo(d):
    con_caja_desplazada(d)
    d.xref_set_key(d[0].xref, "CropBox", "[-80 -30 280 220]")
    d.xref_set_key(d[0].xref, "Rotate", "270")


def con_giro_heredado(d):
    padre = int(d.xref_get_key(d[0].xref, "Parent")[1].split()[0])
    d.xref_set_key(d[0].xref, "Rotate", "null")
    d.xref_set_key(padre, "Rotate", "90")


@pytest.mark.parametrize(
    "preparar", [None, con_caja_desplazada, con_recorte_y_giro, con_todo, con_giro_heredado]
)
@pytest.mark.parametrize("por_zona", [False, True])
def test_paginas_recortadas_giradas_o_desplazadas(preparar, por_zona):
    original = pdf_con(((120, 100), f"De {NOMBRE} y más"), ((120, 130), "Otra línea"), preparar=preparar)
    with pymupdf.open(stream=original) as d:
        # search_for no tiene en cuenta el giro; las zonas se expresan tal como se ve la página.
        r, caja = d[0].search_for(NOMBRE)[0] * d[0].rotation_matrix, d[0].rect
    zona = Zona(0, ((r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)))
    limpio, _ = limpiar(original, [] if por_zona else [Dato(NOMBRE)], [zona] if por_zona else [])
    t = texto(limpio)
    assert "Ruiz" not in t and "y más" in t and "Otra línea" in t
    with pymupdf.open(stream=limpio) as d:
        assert d[0].rect == caja
        negro = d[0].get_pixmap(clip=r + (3, 4, -3, -4), colorspace="gray")
        assert max(negro.samples) < 40


def test_texto_fuera_de_la_hoja():
    original = pdf_con(((50, 100), "Visible"), ((50, 900), NOMBRE))
    assert inspeccionar(original, [NOMBRE], visual=False)
    limpio, _ = limpiar(original, [Dato(NOMBRE)])
    assert not inspeccionar(limpio, [NOMBRE], visual=False)


# --- Imágenes


def test_escaneado_con_capa_ocr_borra_texto_y_pixeles():
    def preparar(d):
        img = Image.new("L", (800, 600), 255)
        img.paste(0, (100, 180, 260, 205))  # «texto» escaneado bajo la capa OCR
        b = io.BytesIO()
        img.save(b, "PNG")
        d[0].insert_image(d[0].rect, stream=b.getvalue())
        d[0].insert_text((50, 100), NOMBRE, render_mode=3)

    limpio, _ = limpiar(pdf_con(preparar=preparar), [Dato(NOMBRE)])
    assert "Ruiz" not in texto(limpio)
    with pymupdf.open(stream=limpio) as d:
        xref = d[0].get_images()[0][0]
        px = pymupdf.Pixmap(d, xref)
        a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.stride)[:, : px.width]
    assert a[185:200, 105:200].max() == 0
    assert a[300:].min() == 255


def test_las_mascaras_conservan_su_aspecto():
    def preparar(d):
        bits = np.ones((60, 200), bool)
        bits[20:40, 50:150] = False  # en una máscara, el bit 0 pinta
        x = d.get_new_xref()
        d.update_object(
            x, "<</Type/XObject/Subtype/Image/Width 200/Height 60/ImageMask true/BitsPerComponent 1>>"
        )
        d.update_stream(x, np.packbits(bits, axis=1).tobytes(), new=True)
        p = d[0]
        p.insert_text((10, 20), "Texto")
        recursos = d.xref_get_key(p.xref, "Resources")
        donde = int(recursos[1].split()[0]) if recursos[0] == "xref" else p.xref
        d.xref_set_key(donde, "XObject" if recursos[0] == "xref" else "Resources/XObject", f"<</M {x} 0 R>>")
        c = p.get_contents()[-1]
        d.update_stream(c, d.xref_stream(c) + b"\nq 0 0 1 rg 200 0 0 60 100 100 cm /M Do Q")

    original = pdf_con(preparar=preparar)
    limpio, _ = limpiar(original, [])
    assert gris(original).min() < 100
    assert np.abs(gris(original) - gris(limpio)).max() < 30


# --- Documento


def test_sin_datos_el_aspecto_no_cambia(corpus):
    original = (corpus[0] / "pdf" / "contrato-01.pdf").read_bytes()
    assert np.abs(gris(original, 100) - gris(limpiar(original, [])[0], 100)).max() < 40


def test_la_capa_oculta_sigue_oculta(corpus):
    original = (corpus[0] / "trampa" / "capa_oculta.pdf").read_bytes()
    limpio, _ = limpiar(original, [])
    assert np.abs(gris(original) - gris(limpio)).max() < 40
    with pymupdf.open(stream=limpio) as d:
        ((xref, capa),) = d.get_ocgs().items()
        assert d.get_layer()["off"] == [xref] and "Borrador" not in capa["name"]


def test_rechaza_lo_que_no_puede_limpiar():
    with pymupdf.open(stream=pdf_con(((50, 100), NOMBRE))) as d:
        protegido = d.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    for malo in (protegido, b"no es un PDF", b""):
        with pytest.raises(ErrorLimpieza):
            limpiar(malo, [Dato(NOMBRE)])


def test_modo_seguro_solo_contiene_imagenes(corpus):
    original = (corpus[0] / "pdf" / "resolucion-01.pdf").read_bytes()
    with pymupdf.open(stream=original) as d:
        paginas, caja = d.page_count, d[0].rect
    seguro = modo_seguro(limpiar(original, [])[0])
    with pymupdf.open(stream=seguro) as d:
        assert d.page_count == paginas and d[0].rect == caja
        assert not any(p.get_text().strip() or p.get_fonts() for p in d)
    a, b = gris(original, 72), gris(seguro, 72)
    assert np.corrcoef(a.ravel(), b.ravel())[0, 1] > 0.85


# --- Búsqueda


def celdas(*filas, pagina=0):
    """Caracteres de 6x10 puntos a partir de (x, y, texto), en el orden indicado."""
    u = []
    for n, (x, y, t) in enumerate(filas):
        for i, c in enumerate(t):
            a, b = x + 6 * i, x + 6 * i + 6
            u.append(Unidad(c, ((a, y), (b, y), (b, y + 10), (a, y + 10)), n + 1000 * pagina, pagina))
    return u


def leido(hallazgos):
    return [" ".join("".join(u.texto for u in h).split()) for h in hallazgos]


def test_buscar_ignora_el_formato_e_incluye_los_signos_del_valor():
    assert leido(buscar(celdas((0, 0, "tel +34 600-000 123.")), "+34 600 000 123")) == ["+34 600-000 123"]


def test_nombre_partido_en_una_celda():
    u = celdas((0, 0, "GIL RUIZ,"), (200, 0, "99000000X"), (0, 12, "ANA"), (0, 24, "OTRO"))
    assert not buscar(u, "GIL RUIZ, ANA")
    assert leido(buscar_en_columnas(u, "GIL RUIZ, ANA")) == ["GILRUIZ,ANA"]


def test_nombre_partido_en_una_celda_leida_por_ocr():
    def palabra(x, y, texto, linea):
        return Unidad(texto, ((x, y), (x + 40, y), (x + 40, y + 10), (x, y + 10)), linea)

    u = [
        palabra(0, 0, "GIL", 1),
        palabra(45, 0, "RUIZ,", 1),
        palabra(200, 0, "99000000X", 1),
        palabra(0, 14, "ANA", 2),
    ]
    assert leido(buscar_en_columnas(u, "GIL RUIZ, ANA")) == ["GILRUIZ,ANA"]


def test_nombre_partido_entre_paginas():
    u = celdas((0, 700, "GIL RUIZ,"), (200, 700, "X")) + celdas((200, 50, "Y"), (0, 50, "ANA"), pagina=1)
    assert leido(buscar_en_columnas(u, "GIL RUIZ, ANA")) == ["GILRUIZ,ANA"]


def test_las_columnas_no_unen_trozos_de_palabras():
    assert not buscar_en_columnas(celdas((0, 0, "Matricula"), (0, 12, "Coruña")), "A Coruña")


def test_contiene_no_confunde_ruido_binario_con_valores_cortos():
    assert contiene("i-a.g/o", ["Iago"]) == {"Iago"}
    assert not contiene("i-a.g/o", ["Iago"], binario=True)
    assert contiene("xx Iago", ["Iago"], binario=True) == {"Iago"}
