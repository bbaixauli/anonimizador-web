import hashlib
import json
import re

import numpy as np
import pymupdf
import pytest
import zxingcpp
from stdnum import iban as std_iban
from stdnum import luhn
from stdnum.es import ccc as std_ccc
from stdnum.es import cif as std_cif
from stdnum.es import dni as std_dni
from stdnum.es import nie as std_nie

from evaluacion.corpus.__main__ import generar, preparar
from evaluacion.corpus.escaneado import CALIDADES
from evaluacion.corpus.modelo import PREDEFINIDOS, PROPIOS
from evaluacion.corpus.plantillas import TIPOS


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    destino = tmp_path_factory.mktemp("corpus")
    return destino, generar(destino, semilla=7, variantes=3)


def fichas(corpus, carpeta):
    destino, _ = corpus
    return [json.loads(r.read_text(encoding="utf-8")) for r in sorted((destino / carpeta).glob("*.json"))]


def solo_alfanumericos(texto):
    return "".join(c for c in texto if c.isalnum())


def test_cada_infotipo_predefinido_tiene_positivos_y_negativos(corpus):
    vistos = {(a["infotipo"], a["clase"]) for f in fichas(corpus, "pdf") for a in f["anotaciones"]}
    faltan = [(i, c) for i in PREDEFINIDOS for c in ("positivo", "negativo") if (i, c) not in vistos]
    assert not faltan
    assert all((i, "positivo") in vistos for i in PROPIOS)
    assert {i for i, _ in vistos} <= set(PREDEFINIDOS + PROPIOS)


def test_hay_documentos_de_varias_paginas(corpus):
    assert any(z["pagina"] > 0 for f in fichas(corpus, "pdf") for a in f["anotaciones"] for z in a["zonas"])


def test_las_posiciones_coinciden_con_el_texto(corpus):
    for f in fichas(corpus, "pdf"):
        texto = (corpus[0] / f["texto"]).read_text(encoding="utf-8")
        for a in f["anotaciones"]:
            assert texto[a["inicio"] : a["fin"]] == a["valor"]


def test_las_zonas_contienen_el_valor_en_el_pdf(corpus):
    partidas = 0
    for f in fichas(corpus, "pdf"):
        with pymupdf.open(corpus[0] / f["pdf"]) as pdf:
            for a in f["anotaciones"]:
                leido = ""
                for z in a["zonas"]:
                    (x0, y0), _, (x1, y1), _ = z["cuad"]
                    for b in pdf[z["pagina"]].get_text("rawdict")["blocks"]:
                        for c in (c for ln in b["lines"] for s in ln["spans"] for c in s["chars"]):
                            cx, cy = (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2
                            if x0 < cx < x1 and y0 < cy < y1:
                                leido += c["c"]
                assert solo_alfanumericos(leido) == solo_alfanumericos(a["valor"]), (f["id"], a["valor"])
                partidas += len(a["zonas"]) > 1
    assert partidas, "el corpus debe incluir entidades partidas entre líneas"


def test_toda_anotacion_positiva_esta_completa(corpus):
    """Un valor positivo no puede aparecer en otro lugar del texto sin anotar."""
    for f in fichas(corpus, "pdf"):
        texto = (corpus[0] / f["texto"]).read_text(encoding="utf-8")
        tramos = [(a["inicio"], a["fin"]) for a in f["anotaciones"]]
        for a in (a for a in f["anotaciones"] if a["clase"] == "positivo"):
            i = -1
            while (i := texto.find(a["valor"], i + 1)) >= 0:
                assert any(ini <= i and i + len(a["valor"]) <= fin for ini, fin in tramos), (
                    f["id"],
                    a["valor"],
                )


@pytest.mark.parametrize(
    ("infotipo", "validar"),
    [("DNI", lambda v: std_dni.is_valid(solo_alfanumericos(v))), ("NIE", std_nie.is_valid), ("CIF", std_cif.is_valid), ("IBAN", std_iban.is_valid),
     ("CCC", std_ccc.is_valid), ("TARJETA", lambda v: luhn.is_valid(v.replace(" ", ""))),
     ("NSS", lambda v: (d := solo_alfanumericos(v)).isdigit() and len(d) == 12 and int(d[:10]) % 97 == int(d[10:]))],
)  # fmt: skip
def test_digitos_de_control(corpus, infotipo, validar):
    for f in fichas(corpus, "pdf"):
        for a in (a for a in f["anotaciones"] if a["infotipo"] == infotipo and a["clase"] != "opcional"):
            assert bool(validar(a["valor"])) == (a["clase"] == "positivo"), a["valor"]


def test_los_escaneados_no_tienen_texto_y_sus_zonas_caen_sobre_tinta(corpus):
    escaneados = fichas(corpus, "escaneados")
    assert len(escaneados) == len(TIPOS) * len(CALIDADES)
    for f in escaneados:
        with pymupdf.open(corpus[0] / f["pdf"]) as pdf:
            assert not "".join(p.get_text() for p in pdf).strip()
            pixeles = []
            for p in pdf:
                pix = p.get_pixmap(dpi=144, colorspace="gray")
                pixeles.append(
                    np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
                )
            for a in f["anotaciones"]:
                for z in a["zonas"]:
                    xs, ys = zip(*z["cuad"], strict=True)
                    px = pixeles[z["pagina"]]
                    recorte = px[
                        int(min(ys) * 2) : int(max(ys) * 2) + 1, int(min(xs) * 2) : int(max(xs) * 2) + 1
                    ]
                    assert recorte.min() < np.median(px) - 60, (f["id"], a["valor"])


# --- Cada trampa contiene realmente el dato en el elemento que dice


def _objetos(pdf):
    return "\n".join(pdf.xref_object(x) for x in range(1, pdf.xref_length()))


def _imagenes(pdf):
    return [pymupdf.Pixmap(pdf, i[0]) for i in pdf[0].get_images()]


def _codigos(pdf):
    textos = []
    for pix in _imagenes(pdf):
        gris = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        px = np.frombuffer(gris.samples, np.uint8).reshape(gris.height, gris.stride)[:, : gris.width].copy()
        textos += [b.text for b in zxingcpp.read_barcodes(px)]
    return "\n".join(textos)


def _tinta(pix, desde=0.0):
    """Oscuridad mínima de una imagen por debajo de la altura relativa indicada."""
    gris = pymupdf.Pixmap(pymupdf.csGRAY, pix)
    px = np.frombuffer(gris.samples, np.uint8).reshape(gris.height, gris.stride)[:, : gris.width]
    return px[int(gris.height * desde) :].min()


def _octal(texto):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), texto)


def _literal(pdf):
    """Cadenas del PDF decodificadas, incluidas las hexadecimales UTF-16."""
    texto = _octal(_objetos(pdf))
    for h in re.findall(r"<([0-9A-Fa-f\s]{4,})>", texto):
        b = bytes.fromhex(re.sub(r"\s", "", h))
        texto += "\n" + (b.decode("utf-16") if b[:2] in (b"\xfe\xff", b"\xff\xfe") else b.decode("latin-1"))
    return texto


EXTRAER = {
    "metadatos": lambda pdf, _: str(pdf.metadata) + pdf.get_xml_metadata(),
    "marcadores": lambda pdf, _: str(pdf.get_toc()),
    "anotaciones": lambda pdf, _: "".join(str(a.info) for a in pdf[0].annots()),
    "formulario": lambda pdf, _: "\n".join(w.field_value for w in pdf[0].widgets()),
    "adjunto": lambda pdf, _: pdf.embfile_get(0).decode(),
    "enlaces": lambda pdf, _: "".join(e["uri"] for e in pdf[0].get_links()).replace("%20", " "),
    "texto_alternativo": lambda pdf, _: _literal(pdf),
    "texto_real": lambda pdf, _: _octal("".join(pdf.xref_stream(c).decode("latin-1") for c in pdf[0].get_contents())),
    "javascript": lambda pdf, _: _literal(pdf),
    "imagen_exif": lambda pdf, _: "".join(
        b.decode("latin-1") + b.decode("utf-16-le", "ignore") + b[1:].decode("utf-16-le", "ignore")
        for b in (pdf.xref_stream_raw(i[0]) for i in pdf[0].get_images())
    ),
    "codigo_qr": lambda pdf, _: _codigos(pdf),
    "codigo_barras": lambda pdf, _: _codigos(pdf),
    "csv_original": lambda pdf, _: _codigos(pdf),
    "texto_fuera": lambda pdf, _: (pdf[0].set_cropbox(pdf[0].mediabox), pdf[0].get_text())[1],
}  # fmt: skip
POR_PAGINA = ("objeto_reutilizable", "texto_invisible", "texto_blanco", "texto_tapado", "capa_oculta")
EN_PIXELES = ("imagen_en_linea", "imagen_pixeles", "imagen_recortada", "miniatura")


def _trampas(corpus):
    return {t["id"]: t for t in corpus[1]["trampas"]}


def test_todas_las_trampas_tienen_comprobacion(corpus):
    comprobadas = {*EXTRAER, *POR_PAGINA, *EN_PIXELES, "version_anterior", "firma_digital"}
    assert comprobadas == set(_trampas(corpus))


@pytest.mark.parametrize("id", EXTRAER)
def test_trampa_contiene_el_dato(corpus, id):
    t = _trampas(corpus)[id]
    with pymupdf.open(corpus[0] / t["pdf"]) as pdf:
        contenido = EXTRAER[id](pdf, t)
    for oculto in t["ocultos"]:
        assert oculto in contenido


@pytest.mark.parametrize("id", POR_PAGINA)
def test_trampa_de_texto_repite_el_dato_en_la_pagina(corpus, id):
    t = _trampas(corpus)[id]
    with pymupdf.open(corpus[0] / t["pdf"]) as pdf:
        ocg = pdf.get_ocgs()
        if ocg:
            assert not any(o["on"] for o in ocg.values())
            # La extracción ignora las capas apagadas: hay que activarla y reabrir el PDF.
            assert not pdf[0].get_text(clip=(50, 495, 545, 785)).strip()
            pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties/D/OFF", "[]")
            pdf = pymupdf.open(stream=pdf.tobytes())
        zona = pdf[0].get_text(clip=(50, 495, 545, 785), flags=pymupdf.TEXTFLAGS_TEXT)
        crudo = b"".join(pdf.xref_stream(c) for c in pdf[0].get_contents())
    assert all(o in zona for o in t["ocultos"])
    if id == "texto_invisible":
        assert b"3 Tr" in crudo


def test_trampas_en_pixeles(corpus):
    for id in EN_PIXELES:
        with pymupdf.open(corpus[0] / _trampas(corpus)[id]["pdf"]) as pdf:
            if id == "imagen_en_linea":
                assert not pdf[0].get_images()
                assert _tinta(pdf[0].get_pixmap(clip=(56, 532, 506, 592))) < 60
            elif id == "miniatura":
                xref = int(pdf.xref_get_key(pdf[0].xref, "Thumb")[1].split()[0])
                assert min(pdf.xref_stream(xref)) < 60
            else:
                assert _tinta(_imagenes(pdf)[0], 0.5 if id == "imagen_recortada" else 0) < 60
            if id == "imagen_recortada":
                visible = pdf[0].get_pixmap(clip=(56, 562, 506, 620))
                assert _tinta(visible) > 200


def test_version_anterior(corpus):
    t = _trampas(corpus)["version_anterior"]
    datos = (corpus[0] / t["pdf"]).read_bytes()
    assert datos.count(b"%%EOF") == 2
    zona = (50, 495, 545, 785)
    with pymupdf.open(stream=datos) as actual:
        assert not actual[0].get_text(clip=zona).strip()
    with pymupdf.open(stream=datos[: datos.index(b"%%EOF") + 5]) as anterior:
        assert all(o in anterior[0].get_text(clip=zona) for o in t["ocultos"])


def test_firma_digital(corpus):
    from pyhanko.pdf_utils.reader import PdfFileReader

    t = _trampas(corpus)["firma_digital"]
    with (corpus[0] / t["pdf"]).open("rb") as f:
        (firma,) = PdfFileReader(f).embedded_signatures
        sujeto = firma.signer_cert.subject.human_friendly
    assert all(o in sujeto for o in t["ocultos"])


# --- Generación


def _huellas(directorio):
    return {
        str(r.relative_to(directorio)): hashlib.sha256(r.read_bytes()).hexdigest()
        for r in directorio.rglob("*")
        if r.is_file() and r.name != "firma_digital.pdf"
    }


def test_la_misma_semilla_genera_los_mismos_ficheros(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    generar(a, 3, 1), generar(b, 3, 1), generar(c, 4, 1)
    assert _huellas(a) == _huellas(b)
    assert _huellas(a) != _huellas(c)


def test_no_borra_un_directorio_ajeno(tmp_path):
    (tmp_path / "importante.txt").write_text("x")
    with pytest.raises(SystemExit):
        preparar(tmp_path)
    assert (tmp_path / "importante.txt").exists()


def test_la_extraccion_conserva_los_datos_y_sus_zonas(corpus):
    """Casi todos los datos salen enteros en el texto extraído, y sus zonas coinciden con las anotadas."""
    from motor.extraccion import Extraido, extraer

    destino, _ = corpus
    total, enteros, situados = 0, 0, 0
    for ficha in sorted((destino / "pdf").glob("*.json")):
        e = Extraido(extraer(ficha.with_suffix(".pdf").read_bytes()))
        for a in json.loads(ficha.read_text(encoding="utf-8"))["anotaciones"]:
            if a["clase"] != "positivo":
                continue
            total += 1
            patron = r"\s+".join(map(re.escape, a["valor"].split()))
            zonas = [z for m in re.finditer(patron, e.texto) for z in e.zonas(m.start(), m.end())]
            if not zonas:
                continue
            enteros += 1
            if all(
                any(
                    z.pagina == anotada["pagina"]
                    and pymupdf.Rect(z.caja).intersects(pymupdf.Quad(anotada["cuad"]).rect)
                    for z in zonas
                )
                for anotada in a["zonas"]
            ):
                situados += 1
    assert enteros / total > 0.99
    assert situados == enteros
