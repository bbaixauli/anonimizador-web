"""Validación del logotipo y del favicon que sube la administración.

Se aceptan SVG, PNG y WebP. El formato se reconoce por el contenido, nunca por la extensión.

- PNG y WebP se vuelven a codificar con Pillow: así se descartan los metadatos y cualquier contenido que no
  sea la imagen.
- Un SVG es un documento XML que puede llevar código. Se analiza sin entidades, DTD ni red, y solo se
  conservan los elementos y atributos de una lista. Fuera quedan `script`, `foreignObject`, los atributos
  `on*`, los enlaces que no apuntan al propio documento, `@import` y `url()` externas.

Además, se sirven con una política de contenido que no permite ejecutar nada (`nucleo.vistas.imagen`).
"""

import io
import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from lxml import etree
from PIL import Image

MAXIMO = 200 * 1024
LADO_MAXIMO = 4096
SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}"
ELEMENTOS = {
    "svg", "g", "defs", "symbol", "use", "title", "desc", "style", "path", "rect", "circle", "ellipse", "line",
    "polyline", "polygon", "text", "tspan", "linearGradient", "radialGradient", "stop", "clipPath", "mask",
    "pattern",
}  # fmt: skip
ATRIBUTOS = {
    "id", "class", "style", "viewBox", "width", "height", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r",
    "rx", "ry", "fx", "fy", "d", "points", "transform", "fill", "fill-opacity", "fill-rule", "stroke",
    "stroke-width", "stroke-opacity", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
    "stroke-dasharray", "stroke-dashoffset", "opacity", "clip-path", "clip-rule", "mask", "offset",
    "stop-color", "stop-opacity", "gradientUnits", "gradientTransform", "spreadMethod", "patternUnits",
    "patternTransform", "patternContentUnits", "clipPathUnits", "maskUnits", "maskContentUnits",
    "preserveAspectRatio", "version", "font-family", "font-size", "font-weight", "font-style", "text-anchor",
    "letter-spacing", "dominant-baseline", "display", "visibility", "color", "href",
}  # fmt: skip
# En los estilos solo se admiten referencias al propio documento: url(#degradado).
PELIGROSO = re.compile(r"@import|expression\s*\(|javascript:|url\(\s*(?!['\"]?#)|\\", re.IGNORECASE)


def validar(datos: bytes) -> tuple[str, bytes]:
    """Devuelve el tipo MIME y la imagen limpia. Lanza `ValidationError` con un motivo comprensible."""
    if len(datos) > MAXIMO:
        raise ValidationError(_("La imagen ocupa más de 200 KB."))
    if datos.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", _rehacer(datos, "PNG")
    if datos[:4] == b"RIFF" and datos[8:12] == b"WEBP":
        return "image/webp", _rehacer(datos, "WEBP")
    if b"<svg" in datos[:4096]:
        return "image/svg+xml", _svg(datos)
    raise ValidationError(_("La imagen debe estar en formato SVG, PNG o WebP."))


def _rehacer(datos: bytes, formato: str) -> bytes:
    try:
        with Image.open(io.BytesIO(datos)) as img:
            if max(img.size) > LADO_MAXIMO:
                raise ValidationError(
                    _("La imagen mide más de %(lado)s píxeles de lado.") % {"lado": LADO_MAXIMO}
                )
            img.load()
            salida = io.BytesIO()
            img.save(salida, formato, **({"lossless": True} if formato == "WEBP" else {}))
            return salida.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise ValidationError(_("No se puede leer la imagen.")) from e


def _svg(datos: bytes) -> bytes:
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, remove_comments=True,
        remove_pis=True,
    )  # fmt: skip
    try:
        raiz = etree.fromstring(datos, parser)
    except etree.XMLSyntaxError as e:
        raise ValidationError(_("El SVG no es un documento XML válido.")) from e
    if raiz.tag != f"{SVG}svg":
        raise ValidationError(_("El fichero no es un SVG."))
    for elemento in list(raiz.iter()):
        if elemento is not raiz and not _admitido(elemento):
            elemento.getparent().remove(elemento)
            continue
        for nombre in list(elemento.attrib):
            if not _atributo(nombre, elemento.attrib[nombre]):
                del elemento.attrib[nombre]
        if etree.QName(elemento).localname == "style" and PELIGROSO.search(elemento.text or ""):
            elemento.getparent().remove(elemento)
    etree.cleanup_namespaces(raiz)
    return etree.tostring(raiz, xml_declaration=True, encoding="utf-8")


def _admitido(elemento) -> bool:
    if not isinstance(elemento.tag, str):  # comentarios, instrucciones, entidades
        return False
    nombre = etree.QName(elemento)
    return nombre.namespace == SVG[1:-1] and nombre.localname in ELEMENTOS


def _atributo(nombre: str, valor: str) -> bool:
    q = etree.QName(nombre)
    if q.namespace == XLINK[1:-1] and q.localname == "href" or q.namespace is None and q.localname == "href":
        return valor.strip().startswith("#")
    if q.namespace is not None or q.localname not in ATRIBUTOS:
        return False
    return not PELIGROSO.search(valor)


# --- Logos permitidos (#170)

MAXIMO_LOGO = 2 * 1024 * 1024
MINIATURA = 160


def logo_permitido(datos: bytes) -> tuple[str, bytes]:
    """La huella perceptiva y una miniatura en PNG de un logo en PNG, JPEG o WebP."""
    from motor.graficos import huella

    if len(datos) > MAXIMO_LOGO:
        raise ValidationError(_("La imagen ocupa más de 2 MB."))
    try:
        with Image.open(io.BytesIO(datos)) as img:
            if img.format not in ("PNG", "JPEG", "WEBP"):
                raise ValidationError(_("La imagen debe estar en formato PNG, JPEG o WebP."))
            if max(img.size) > LADO_MAXIMO:
                raise ValidationError(
                    _("La imagen mide más de %(lado)s píxeles de lado.") % {"lado": LADO_MAXIMO}
                )
            img.load()
            h = huella(img)
            img.thumbnail((MINIATURA, MINIATURA))
            if img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGBA")
            b = io.BytesIO()
            img.save(b, "PNG", optimize=True)
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise ValidationError(_("No se puede leer la imagen.")) from e
    return h, b.getvalue()
