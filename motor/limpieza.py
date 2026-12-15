"""Limpieza de lo que no se ve en el PDF ya tachado, para que el dato no quede en otro elemento.

- Imágenes: se leen enteras con OCR, también la parte que un recorte no deja ver, y se borran los valores
  detectados, admitiendo alguna errata. Se tapan los códigos QR y de barras, salvo que se pida
  conservarlos, y todas las imágenes se codifican de nuevo, sin sus metadatos.
- Estructura: el documento se reconstruye con una lista de elementos permitidos. Desaparecen metadatos,
  marcadores, anotaciones, enlaces, formularios, adjuntos, JavaScript, miniaturas, etiquetas con texto
  alternativo, firmas y versiones anteriores.

`limpiar` se ejecuta en el proceso aislado (ver `motor.aislado`), después de `motor.redaccion.tachar`.
"""

import io

import numpy as np
import pikepdf
import pymupdf
import zxingcpp
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageDraw

from .localizar import aproximado
from .ocr import Tesseract
from .redaccion import _escribir_imagen, _escribir_mascara, _guardar
from .vision import normalizar

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

CATALOGO = {"/Type", "/Pages", "/Lang", "/OCProperties"}
PAGINA = {
    "/Type",
    "/Parent",
    "/MediaBox",
    "/CropBox",
    "/Rotate",
    "/UserUnit",
    "/Contents",
    "/Resources",
    "/Group",
}
# Claves que pueden contener texto o datos privados en cualquier objeto y no hacen falta para ver la página.
SOBRANTES = (
    "/Metadata", "/PieceInfo", "/LastModified", "/ActualText", "/Alt", "/Thumb", "/StructParent",
    "/StructParents", "/AA", "/OPI", "/Measure", "/PtData", "/Alternates", "/AF", "/Usage", "/CreatorInfo",
)  # fmt: skip
IMAGEN_MINIMA = 12  # píxeles del lado menor para leerla con OCR


def nombre_de_salida(orden: int, procedimiento: str, extension: str = "pdf") -> str:
    """Nombre del fichero resultante. No usa el original, que puede contener datos personales."""
    tratado = "pseudonimizado" if procedimiento == "pseudonimizar" else "anonimizado"
    return f"documento-{orden:03d}-{tratado}.{extension}"


# --- Imágenes


def _imagen(pdf: pymupdf.Document, xref: int) -> Image.Image:
    pix = pymupdf.Pixmap(pdf, xref)
    if pix.colorspace is None:  # máscara: un solo canal
        return Image.frombytes("L", (pix.width, pix.height), pix.samples)
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return Image.frombytes("L" if pix.n == 1 else "RGB", (pix.width, pix.height), pix.samples)


def _errores(objetivo: str) -> int:
    """Erratas que se admiten al buscar en lo leído: una, o dos en los valores largos. Ninguna si es corto."""
    if len(objetivo) < 6:
        return 0
    return 2 if len(objetivo) >= 16 else 1


def _valores_en_imagen(img: Image.Image, valores: list[str], lector, idiomas) -> list[tuple]:
    """Rectángulos, en píxeles, de los valores que se leen en la imagen."""
    palabras = lector.leer(img, tuple(idiomas), modo=11)  # texto disperso: sellos, firmas, recortes
    texto, origen = "", []
    for n, p in enumerate(palabras):
        limpio = normalizar(p.texto)
        texto += limpio
        origen += [n] * len(limpio)
    formas = []
    for valor in valores:
        objetivo = normalizar(valor)
        if not objetivo:
            continue
        for a, b in aproximado(texto, objetivo, _errores(objetivo)):
            usadas = [palabras[i] for i in sorted(set(origen[a:b]))]
            letra = max(p.caja[3] - p.caja[1] for p in usadas)
            # Con una errata, una letra puede haber quedado fuera de la caja: se añade un margen.
            formas.append(
                (
                    min(p.caja[0] for p in usadas) - letra,
                    min(p.caja[1] for p in usadas) - 2,
                    max(p.caja[2] for p in usadas) + letra,
                    max(p.caja[3] for p in usadas) + 2,
                )
            )
    return formas


def _imagenes(pdf: pymupdf.Document, valores, conservar_codigos, idiomas, informe) -> dict:
    # Sin OCR no se puede comprobar el contenido de las imágenes: `Tesseract` lanza `SinOCR`.
    lector = Tesseract() if valores else None
    salida = {}
    for xref in range(1, pdf.xref_length()):
        if pdf.xref_get_key(xref, "Subtype")[1] != "/Image":
            continue
        mascara = pdf.xref_get_key(xref, "ImageMask")[1] == "true"
        img = _imagen(pdf, xref)
        formas: list[tuple] = []
        if min(img.size) >= IMAGEN_MINIMA:
            if not conservar_codigos:
                for c in zxingcpp.read_barcodes(np.array(img.convert("L"))):
                    p = c.position
                    formas.append(
                        [(q.x, q.y) for q in (p.top_left, p.top_right, p.bottom_right, p.bottom_left)]
                    )
                    informe["codigos"] += 1
            if lector:
                gris = img.convert("L")
                if mascara:  # en una máscara, la tinta es 255: se invierte para leerla
                    gris = Image.eval(gris, lambda v: 255 - v)
                formas += _valores_en_imagen(gris, valores, lector, idiomas)
        if formas:
            informe["imagenes"] += 1
            lienzo = ImageDraw.Draw(img)
            negro = 255 if mascara else (0 if img.mode == "L" else (0, 0, 0))
            for f in formas:
                if isinstance(f[0], tuple):
                    lienzo.polygon(f, fill=negro, outline=negro, width=3)
                else:
                    lienzo.rectangle(f, fill=negro)
        # Todas se codifican de nuevo: así no conservan metadatos (EXIF, XMP) ni datos tras su final.
        salida[xref] = (img, mascara)
    return salida


# --- Estructura


def _recorrer(obj):
    """Diccionarios contenidos directamente en un objeto, incluido él mismo."""
    if isinstance(obj, Dictionary | pikepdf.Stream):
        yield obj
        hijos = [v for _, v in obj.items()]
    elif isinstance(obj, Array):
        hijos = list(obj)
    else:
        return
    for h in hijos:
        if isinstance(h, pikepdf.Object) and not h.is_indirect:
            yield from _recorrer(h)


def limpiar(
    datos: bytes, *, valores: list[str], conservar_codigos: bool = False, idiomas=("spa",)
) -> tuple[dict, bytes]:
    """Devuelve un informe y un PDF nuevo que solo conserva lo necesario para ver las páginas.

    `valores`: los datos detectados, que se buscan también dentro de todas las imágenes.
    """
    informe = {"codigos": 0, "imagenes": 0}
    with pymupdf.open(stream=datos, filetype="pdf") as pdf:
        imagenes = _imagenes(pdf, valores, conservar_codigos, idiomas, informe)
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        for xref, (img, mascara) in imagenes.items():
            obj = pdf.get_object(xref, 0)
            if mascara:
                _escribir_mascara(obj, img)
            else:
                _escribir_imagen(obj, img, obj.get("/Filter") in (Name.DCTDecode, Name.JPXDecode))
        for pag in pdf.pages:
            for clave in [k for k in pag.obj if k not in PAGINA]:
                del pag.obj[clave]
        for clave in [k for k in pdf.Root if k not in CATALOGO]:
            del pdf.Root[clave]
        for clave in [k for k in pdf.trailer if k not in ("/Root", "/Size")]:
            del pdf.trailer[clave]
        for obj in pdf.objects:
            for d in _recorrer(obj):
                for clave in SOBRANTES:
                    if clave in d:
                        del d[clave]
        intermedio = _guardar(pdf)
    # Segunda vuelta: los objetos que han quedado sin referencias ya no se copian. El documento es nuevo,
    # sin versiones anteriores.
    with pikepdf.open(io.BytesIO(intermedio)) as pdf:
        pdf.remove_unreferenced_resources()
        return informe, _guardar(pdf)
