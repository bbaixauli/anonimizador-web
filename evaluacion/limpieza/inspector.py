"""Busca valores en todos los elementos de un PDF.

Lee la estructura con pikepdf, sin depender de la librería que elimina los datos, y usa PyMuPDF solo para
extraer el texto de las páginas, decodificar imágenes y representarlas.
"""

import io
import re
from urllib.parse import unquote

import numpy as np
import pikepdf
import pymupdf
import zxingcpp
from PIL import Image

from .buscar import Unidad, buscar_aproximado, contiene, normalizar, ocr

FIN = b"%%EOF"
TODO = pymupdf.INFINITE_RECT()  # sin esto no se extrae el texto situado fuera de la hoja


def imagen(pdf: pymupdf.Document, xref: int) -> Image.Image:
    pix = pymupdf.Pixmap(pdf, xref)
    if pix.colorspace is None:  # máscara: un solo canal
        return Image.frombytes("L", (pix.width, pix.height), pix.samples)
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return Image.frombytes("L" if pix.n == 1 else "RGB", (pix.width, pix.height), pix.samples)


def abrir_entero(pdf: pymupdf.Document) -> pymupdf.Document:
    """Copia sin recorte ni giro, en la que todo el contenido es alcanzable.

    Escribe las cajas directamente: `set_cropbox` falla si el origen de la hoja no es (0, 0).
    """
    for n in range(pdf.page_count):
        pag = pdf[n]
        x0, y0, x1, y1 = pag.mediabox
        caja = f"[{x0:.4f} {y0:.4f} {x1:.4f} {y1:.4f}]"
        pdf.xref_set_key(pag.xref, "MediaBox", caja)
        pdf.xref_set_key(pag.xref, "CropBox", caja)
        pdf.xref_set_key(pag.xref, "Rotate", "0")
    return pymupdf.open(stream=pdf.tobytes())


def codigos(img: Image.Image) -> list:
    return list(zxingcpp.read_barcodes(np.array(img.convert("L"))))


def _decodificar(b: bytes) -> str:
    """Todas las lecturas plausibles de unos bytes: no se sabe qué codificación usó quien los escribió."""
    textos = [b.decode("latin-1"), b.decode("utf-8", "ignore")]
    if b"\0" in b:
        for desfase in (0, 1):
            textos += [b[desfase:].decode(c, "ignore") for c in ("utf-16-le", "utf-16-be")]
    return "\n".join(textos)


def _cadenas(obj):
    """Cadenas y nombres de un objeto, sin seguir referencias: cada objeto indirecto se visita aparte."""
    if isinstance(obj, pikepdf.String):
        yield str(obj)
        yield _decodificar(bytes(obj))
    elif isinstance(obj, pikepdf.Name):
        yield str(obj)
    elif isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
        for clave, valor in obj.items():
            yield clave
            if not getattr(valor, "is_indirect", False):
                yield from _cadenas(valor)
    elif isinstance(obj, pikepdf.Array):
        for valor in obj:
            if not getattr(valor, "is_indirect", False):
                yield from _cadenas(valor)


def _url(texto: str) -> str:
    return unquote(texto) if "%" in texto else ""


def _estructura(datos: bytes):
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        for obj in [pdf.trailer, *pdf.objects]:
            texto = "\n".join(_cadenas(obj))
            yield "estructura", texto + _url(texto)
            if isinstance(obj, pikepdf.Stream):
                try:
                    yield "flujos", _decodificar(obj.read_bytes())
                except pikepdf.PdfError:
                    pass  # compresión de imagen: se lee como imagen
                yield "flujos", _decodificar(obj.read_raw_bytes())


def _texto(datos: bytes):
    """Texto con todas las capas activas y sin recortar a la parte visible de la página."""
    banderas = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_MEDIABOX_CLIP
    ignorar_real = getattr(pymupdf, "TEXT_IGNORE_ACTUALTEXT", 0)
    with pymupdf.open(stream=datos) as pdf:
        if pdf.get_ocgs():
            pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", "null")
        for pag in abrir_entero(pdf):
            # ActualText sustituye al texto dibujado: se leen los dos.
            yield "texto", pag.get_text(flags=banderas, clip=TODO)
            if ignorar_real:
                yield "texto", pag.get_text(flags=banderas | ignorar_real, clip=TODO)


def _partidos(datos: bytes, valores: list[str]):
    """Valores cuyas palabras siguen próximas entre sí, aunque la extracción las separe.

    Usa la distancia entre palabras, no el orden de lectura, para no compartir errores con la limpieza.
    """
    with pymupdf.open(stream=datos) as pdf:
        for pag in pdf:
            sueltas = [(normalizar(w[4]), pymupdf.Rect(w[:4])) for w in pag.get_text("words", clip=TODO)]
            for valor in valores:
                partes = [p for p in map(normalizar, valor.split()) if p]
                if len(partes) < 2:
                    continue
                activos = [r for t, r in sueltas if t == partes[0]]
                for parte in partes[1:]:
                    activos = [r for t, r in sueltas if t == parte and any(_proximas(a, r) for a in activos)]
                if activos:
                    yield "texto partido", valor


def _proximas(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    alto = max(a.height, b.height)
    bajada = b.y0 - a.y0
    if abs(bajada) < 0.5 * alto:
        return -1 < b.x0 - a.x1 < 1.5 * alto
    return 0 < bajada < 2.5 * alto and abs(b.x0 - a.x0) < 25 * alto


def _imagenes(datos: bytes):
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        # Las miniaturas pueden no declarar que son imágenes: se reconocen por sus dimensiones.
        xrefs = [o.objgen[0] for o in pdf.objects if isinstance(o, pikepdf.Stream) and "/Width" in o]
    with pymupdf.open(stream=datos) as pdf:
        for xref in xrefs:
            pdf.xref_set_key(xref, "Subtype", "/Image")
            yield from _leer_imagen(imagen(pdf, xref), "imágenes")


def _leer_imagen(img: Image.Image, lugar: str):
    if min(img.size) < 12:
        return
    palabras = ocr(img, 11)
    yield lugar, " ".join(u.texto for u in palabras)
    if lugar == "imágenes":  # en el aspecto, un dato legítimo muy parecido (otra fecha) daría una falsa fuga
        yield lugar, palabras
    for c in codigos(img):
        yield "códigos", c.text + "\n" + _url(c.text)


def _aspecto(datos: bytes):
    with pymupdf.open(stream=datos) as pdf:
        for pag in pdf:
            pix = pag.get_pixmap(dpi=200)
            yield from _leer_imagen(Image.frombytes("RGB", (pix.width, pix.height), pix.samples), "aspecto")


def inspeccionar(datos: bytes, valores: list[str], *, visual: bool = True) -> dict[str, set[str]]:
    """Lugares del PDF en los que sigue apareciendo algún valor."""
    fugas: dict[str, set[str]] = {}

    def anotar(lugar: str, texto: str | list[Unidad]) -> None:
        if isinstance(texto, list):  # palabras de OCR: se admiten erratas
            hallados = {v for v in valores if buscar_aproximado(texto, v)}
        else:
            hallados = contiene(
                texto, valores, binario=lugar in ("flujos", "fichero", "versiones anteriores")
            )
        if hallados:
            fugas.setdefault(lugar, set()).update(hallados)

    lectores = [_estructura, _texto] + ([_imagenes, _aspecto] if visual else [])
    for leer in lectores:
        for lugar, texto in leer(datos):
            anotar(lugar, texto)
    for lugar, valor in _partidos(datos, valores):
        fugas.setdefault(lugar, set()).add(valor)
    anotar("fichero", _decodificar(datos))
    # Cada guardado incremental termina en %%EOF: todo lo anterior es una versión completa.
    cortes = [m.end() for m in re.finditer(re.escape(FIN), datos)][:-1]
    for corte in cortes:
        try:
            for leer in (_estructura, _texto):
                for _, texto in leer(datos[:corte]):
                    anotar("versiones anteriores", texto)
        except (pikepdf.PdfError, pymupdf.FileDataError, RuntimeError):
            continue
    return fugas
