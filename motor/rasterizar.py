"""Modo seguro: un PDF nuevo hecho solo con imágenes de las páginas ya tratadas.

No reutiliza ningún objeto del original: cada página es una imagen y, si se pide, una capa de texto invisible
con el texto que queda en la página tratada, para poder buscar y seleccionar. Se pierde calidad, el texto
deja de ser texto real y el documento deja de ser accesible con un lector de pantalla.

`rasterizar` se ejecuta en el proceso aislado (ver `motor.aislado`), después de `motor.limpieza.limpiar`.
"""

import io
import math

import numpy as np
import pymupdf
from PIL import Image

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

PIXELES_MAXIMOS = 40_000_000  # por página: una hoja muy grande se representa con menos resolución
FUENTE = "helv"


def _png_o_jpeg(pix: pymupdf.Pixmap) -> bytes:
    """PNG en gris si la página no tiene color, que conserva mejor las letras; si no, JPEG."""
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).astype(np.int16)
    salida = io.BytesIO()
    if int((rgb.max(axis=2) - rgb.min(axis=2)).max()) < 16:
        Image.fromarray(rgb.mean(axis=2).astype(np.uint8), "L").save(salida, "PNG", optimize=True)
    else:
        Image.fromarray(rgb.astype(np.uint8), "RGB").save(salida, "JPEG", quality=85)
    return salida.getvalue()


def _tramos(pag: pymupdf.Page):
    """Tramos de texto de la página, con su origen, dirección, tamaño y longitud en la página tal como se ve."""
    giro = pag.rotation_matrix
    visible = pag.rect
    for bloque in pag.get_text(
        "rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    )["blocks"]:
        for linea in bloque.get("lines", []):
            dx, dy = linea["dir"]
            for span in linea["spans"]:
                g = span["chars"]
                while g and g[0]["c"].isspace():
                    g = g[1:]
                while g and g[-1]["c"].isspace():
                    g = g[:-1]
                if g:
                    ox, oy = g[0]["origin"]
                    # Longitud a lo largo de la línea, hasta el final de la última letra.
                    largo = max(
                        (x - ox) * dx + (y - oy) * dy
                        for c in g
                        for x, y in ((c["bbox"][0], c["bbox"][1]), (c["bbox"][2], c["bbox"][3]))
                    )
                    origen = pymupdf.Point(ox, oy) * giro
                    if origen not in visible or largo <= 0:
                        continue
                    v = pymupdf.Point(dx, dy) * pymupdf.Matrix(giro.a, giro.b, giro.c, giro.d, 0, 0)
                    yield "".join(c["c"] for c in g), origen, (v.x, v.y), span["size"], largo


def _escribir(pag: pymupdf.Page, texto: str, origen, direccion, cuerpo: float, largo: float) -> None:
    angulo = round(math.degrees(math.atan2(-direccion[1], direccion[0])) / 90) % 4 * 90
    natural = pymupdf.get_text_length(texto, fontname=FUENTE, fontsize=cuerpo)
    if natural <= 0:
        return
    # El tramo ocupa lo mismo que en el original: así se selecciona lo que se ve.
    escala = pymupdf.Matrix(-angulo) * pymupdf.Matrix(largo / natural, 1) * pymupdf.Matrix(angulo)
    pag.insert_text(
        origen, texto, fontname=FUENTE, fontsize=cuerpo, rotate=angulo, render_mode=3, morph=(origen, escala)
    )


def rasterizar(datos: bytes, *, resolucion: int = 150, capa_texto: bool = True) -> tuple[dict, bytes]:
    """Devuelve un informe y el PDF nuevo, con una imagen por página."""
    informe = {"paginas": 0, "tramos": 0}
    nuevo = pymupdf.open()
    with pymupdf.open(stream=datos, filetype="pdf") as pdf:
        for pag in pdf:
            visible = pag.rect
            dpi = min(
                resolucion, int(72 * math.sqrt(PIXELES_MAXIMOS / max(1.0, visible.width * visible.height)))
            )
            pix = pag.get_pixmap(dpi=max(dpi, 10), alpha=False, annots=False, colorspace=pymupdf.csRGB)
            destino = nuevo.new_page(width=visible.width, height=visible.height)
            destino.insert_image(destino.rect, stream=_png_o_jpeg(pix))
            informe["paginas"] += 1
            if capa_texto:
                for tramo in _tramos(pag):
                    _escribir(destino, *tramo)
                    informe["tramos"] += 1
    salida = nuevo.tobytes(garbage=4, deflate=True, no_new_id=True)
    nuevo.close()
    return informe, salida
