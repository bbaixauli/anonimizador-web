"""Verificación del resultado antes de entregarlo: no puede quedar ningún dato detectado.

Garantiza la ausencia de los datos **detectados**, no que se hayan detectado todos.

1. `contenido` reabre el PDF resultante y saca todo lo que puede contener texto: las cadenas de todos los
   objetos, los flujos descomprimidos, los bytes del fichero, el texto de las páginas (también el
   invisible y el que queda fuera de la hoja), lo que se lee con OCR en cada imagen y en cada página tal
   como se ve, y el contenido de los códigos QR y de barras. Se ejecuta en el proceso aislado.
2. `comprobar` busca en todo ello los valores originales, con sus variantes de formato (mayúsculas, tildes,
   espacios, signos) y, en lo leído con OCR, con alguna errata. Antes se borran los sustitutos, para que los
   datos ficticios no provoquen falsos fallos. Además, repite las reglas de detección sobre el texto de las
   páginas.

El informe no contiene valores: cada fuga indica el lugar y el número del valor en la lista recibida, o el
tipo de dato que han encontrado las reglas.
"""

import io
import re
from collections.abc import Callable, Iterable

import numpy as np
import pikepdf
import pymupdf
import zxingcpp
from PIL import Image

from .localizar import Localizador, aproximado, simplificar
from .ocr import Tesseract

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

TODO = pymupdf.INFINITE_RECT()  # sin esto no se extrae el texto situado fuera de la hoja
RESOLUCION = 200  # para leer las páginas con OCR
IMAGEN_MINIMA = 12
CON_OCR = {"imágenes", "páginas"}  # lugares leídos con OCR: se admiten erratas


# --- 1. Contenido


def _decodificar(b: bytes) -> str:
    """Todas las lecturas plausibles de unos bytes: no se sabe con qué codificación se escribieron."""
    textos = [b.decode("latin-1"), b.decode("utf-8", "ignore")]
    if b"\0" in b:
        for desfase in (0, 1):
            textos += [b[desfase:].decode(c, "ignore") for c in ("utf-16-le", "utf-16-be")]
    return "\n".join(textos)


def _cadenas(pdf: pikepdf.Pdf) -> Iterable[str]:
    vistos = set()

    def recorrer(obj):
        if isinstance(obj, pikepdf.Object) and obj.is_indirect:
            if obj.objgen in vistos:
                return
            vistos.add(obj.objgen)
        if isinstance(obj, pikepdf.String):
            yield str(obj)
            yield _decodificar(bytes(obj))
        elif isinstance(obj, pikepdf.Name):
            yield str(obj)
        elif isinstance(obj, pikepdf.Dictionary | pikepdf.Stream):
            for clave, valor in obj.items():
                yield clave
                yield from recorrer(valor)
        elif isinstance(obj, pikepdf.Array):
            for valor in obj:
                yield from recorrer(valor)

    yield from recorrer(pdf.trailer)
    for obj in pdf.objects:
        yield from recorrer(obj)


def _es_imagen(obj) -> bool:
    # Las miniaturas pueden no declarar que son imágenes: se reconocen por sus dimensiones.
    return isinstance(obj, pikepdf.Stream) and (obj.get("/Subtype") == pikepdf.Name.Image or "/Width" in obj)


def _flujos(pdf: pikepdf.Pdf) -> Iterable[str]:
    for obj in pdf.objects:
        if not isinstance(obj, pikepdf.Stream):
            continue
        if _es_imagen(obj):
            # Los metadatos de un JPEG (EXIF, XMP, comentarios) van sin comprimir dentro de sus bytes.
            if obj.get("/Filter") in (pikepdf.Name.DCTDecode, pikepdf.Name.JPXDecode):
                yield _decodificar(obj.read_raw_bytes())
            continue
        try:
            datos = obj.read_bytes()
        except pikepdf.PdfError:
            datos = obj.read_raw_bytes()
        yield _decodificar(datos)
        # Cadenas hexadecimales de los operadores de texto: <416E61> es «Ana».
        for h in re.findall(rb"<([0-9A-Fa-f\s]{4,})>", datos):
            limpio = re.sub(rb"\s", b"", h)
            if len(limpio) % 2 == 0:
                yield _decodificar(bytes.fromhex(limpio.decode()))


def _imagen(pdf: pymupdf.Document, xref: int) -> Image.Image:
    pix = pymupdf.Pixmap(pdf, xref)
    if pix.colorspace is None:
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        return Image.eval(img, lambda v: 255 - v)  # en una máscara, la tinta es 255
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return Image.frombytes("L" if pix.n == 1 else "RGB", (pix.width, pix.height), pix.samples).convert("L")


def _leer(img: Image.Image, lector: Tesseract, idiomas, modo: int) -> tuple[str, list[str]]:
    """Texto leído con OCR, línea a línea, y el contenido de los códigos."""
    lineas: dict[int, list[str]] = {}
    for p in lector.leer(img, tuple(idiomas), modo=modo):
        lineas.setdefault(p.linea, []).append(p.texto)
    codigos = [c.text for c in zxingcpp.read_barcodes(np.array(img))]
    return "\n".join(" ".join(ps) for ps in lineas.values()), codigos


def contenido(datos: bytes, *, idiomas=("spa",), paginas: bool = True) -> dict:
    """Todo lo que contiene texto en el PDF, como pares de lugar y texto.

    `paginas`: leer con OCR cada página tal como se ve. Es lo más lento; hace falta si alguna página tiene
    imágenes o es una imagen (modo seguro).
    """
    lugares: list[list[str]] = [["fichero", _decodificar(datos)]]
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        lugares += [["estructura", "\n".join(_cadenas(pdf))]]
        lugares += [["flujos", t] for t in _flujos(pdf)]
        imagenes_xref = [o.objgen[0] for o in pdf.objects if _es_imagen(o)]
    lector = Tesseract()
    leidas = imagenes = ilegibles = 0
    with pymupdf.open(stream=datos, filetype="pdf") as pdf:
        lugares.append(["texto", "\n".join(pag.get_text(clip=TODO) for pag in pdf)])
        for xref in imagenes_xref:
            pdf.xref_set_key(xref, "Subtype", "/Image")
            try:
                img = _imagen(pdf, xref)
            except (RuntimeError, ValueError):
                ilegibles += 1  # no se puede comprobar: el resultado no se entregará
                continue
            if min(img.size) < IMAGEN_MINIMA:
                continue
            texto, codigos = _leer(img, lector, idiomas, 11)
            lugares += [["imágenes", texto]] + [["códigos", c] for c in codigos]
            imagenes += 1
        for pag in pdf if paginas else ():
            if not pag.get_images() and not pag.get_drawings():
                continue  # solo texto: ya está en «texto»
            pix = pag.get_pixmap(dpi=RESOLUCION, alpha=False, colorspace=pymupdf.csGRAY)
            img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            texto, codigos = _leer(img, lector, idiomas, 3)
            lugares += [["páginas", texto]] + [["códigos", c] for c in codigos]
            leidas += 1
    return {
        "lugares": lugares,
        "paginas_leidas": leidas,
        "imagenes_leidas": imagenes,
        "imagenes_ilegibles": ilegibles,
    }


# --- 2. Comprobación


def _sin_sustitutos(texto: str, sustitutos: Iterable[str]) -> str:
    """Borra los sustitutos, de los más largos a los más cortos, conservando las posiciones."""
    for s in sorted({s for s in sustitutos if len(s.strip()) >= 2}, key=len, reverse=True):
        texto = texto.replace(s, " " * len(s))
    return texto


def _errores(objetivo: str) -> int:
    if len(objetivo) < 6:
        return 0
    return 2 if len(objetivo) >= 16 else 1


def _aparece(texto: str, valor: str, con_erratas: bool, buscador: Localizador) -> bool:
    if buscador.todas(valor):
        return True
    if not con_erratas:
        return False
    objetivo = simplificar(valor)[0]
    errores = _errores(objetivo)
    if not errores:
        return False
    simple = buscador.simple[0]
    # Como en la búsqueda exacta, no vale una parte de otra palabra: «2024004» no está en «2024/004817». La
    # errata puede estar en un extremo, así que se prueban también los tramos vecinos.
    for a, b in aproximado(simple, objetivo, errores):
        for desde in range(max(0, a - errores), a + errores + 1):
            for hasta in range(max(desde + 1, b - errores), min(len(simple), b + errores) + 1):
                if buscador.limites(desde, hasta) and _distancia(simple[desde:hasta], objetivo) <= errores:
                    return True
    return False


def _distancia(a: str, b: str) -> int:
    """Letras que hay que cambiar, añadir o quitar para pasar de una cadena a la otra."""
    fila = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        anterior, fila[0] = fila[0], i
        for j, y in enumerate(b, 1):
            anterior, fila[j] = fila[j], min(fila[j] + 1, fila[j - 1] + 1, anterior + (x != y))
    return fila[-1]


def comprobar(
    lugares: Iterable[tuple[str, str]],
    valores: list[str],
    *,
    sustitutos: Iterable[str] = (),
    detectar: Callable[[str], Iterable[tuple[int, int, str]]] | None = None,
    datos: bool = False,
) -> list[dict]:
    """Fugas: cada una con su lugar y el número del valor, o el tipo de dato que han encontrado las reglas.

    `detectar(texto)` devuelve los datos que encuentran las reglas, como (inicio, fin, infotipo), ya sin las
    excepciones. Solo se aplica al texto de las páginas: en lo leído con OCR daría falsos fallos.

    Con `datos`, lo que encuentran las reglas lleva también el texto encontrado, para mostrárselo a quien
    recibe el resultado. Nunca debe ir al log.
    """
    sustitutos = list(sustitutos)
    fugas: dict[tuple, dict] = {}
    for lugar, texto in lugares:
        texto = _sin_sustitutos(texto, sustitutos)
        buscador = Localizador(texto)
        for n, valor in enumerate(valores):
            if _aparece(texto, valor, lugar in CON_OCR, buscador):
                fugas.setdefault((lugar, n), {"lugar": lugar, "valor": n})
        if detectar and lugar == "texto":
            for inicio, fin, infotipo in detectar(texto):
                fuga = {"lugar": lugar, "infotipo": infotipo} | ({"dato": texto[inicio:fin]} if datos else {})
                fugas.setdefault((lugar, infotipo, fuga.get("dato")), fuga)
    return list(fugas.values())
