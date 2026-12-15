"""Imágenes: JPG, PNG y TIFF de varias páginas. Se ejecuta en el proceso aislado.

Para tratarlas con las mismas garantías que un PDF escaneado, cada página se convierte en una página de PDF con
la imagen a 150 ppp, que pasa por el proceso completo en modo seguro: OCR, tachado en los píxeles,
verificación. El resultado se vuelve a convertir al formato original desde los píxeles verificados, sin ningún
metadato (EXIF, XMP, IPTC, ICC, comentarios ni miniaturas).
"""

import io

import pymupdf
from PIL import Image, ImageOps, ImageSequence

RESOLUCION = 150  # la del modo seguro: así la página rasterizada tiene los mismos píxeles que la imagen
MAXIMO_PIXELES = 60_000_000  # por página: más es una bomba de descompresión o un escaneo absurdo
Image.MAX_IMAGE_PIXELS = MAXIMO_PIXELES


def _paginas(datos: bytes):
    imagen = Image.open(io.BytesIO(datos))
    imagen.load()
    for pagina in ImageSequence.Iterator(imagen):
        yield ImageOps.exif_transpose(pagina)


def analizar(datos: bytes) -> dict:
    """`{"paginas": n}` o `{"problema": código}`, como `motor.pdf.analizar`."""
    try:
        paginas = 0
        for pagina in _paginas(datos):
            if pagina.width * pagina.height > MAXIMO_PIXELES:
                return {"problema": "complejo"}
            if pagina.width < 16 or pagina.height < 16:
                return {"problema": "vacio"}
            paginas += 1
    except Image.DecompressionBombError:
        return {"problema": "complejo"}
    except (OSError, ValueError, SyntaxError):
        return {"problema": "danado"}
    return {"paginas": paginas} if paginas else {"problema": "vacio"}


def _rgb_o_gris(pagina: Image.Image) -> Image.Image:
    """Sin transparencia (sobre blanco, como se vería impresa) y en gris o en color."""
    if pagina.mode == "P":
        pagina = pagina.convert("RGBA" if "transparency" in pagina.info else "RGB")
    if pagina.mode in ("RGBA", "LA", "PA"):
        fondo = Image.new("RGB", pagina.size, "white")
        rgba = pagina.convert("RGBA")
        fondo.paste(rgba, mask=rgba.getchannel("A"))
        return fondo
    if pagina.mode in ("1", "L", "I", "I;16", "F"):
        return pagina.convert("L")
    return pagina.convert("RGB")


def a_pdf(datos: bytes) -> tuple[dict, bytes]:
    """Un PDF con una página por imagen, del tamaño que la deja a `RESOLUCION` ppp."""
    doc = pymupdf.open()
    for pagina in _paginas(datos):
        pagina = _rgb_o_gris(pagina)
        png = io.BytesIO()
        pagina.save(png, "PNG")
        ancho, alto = pagina.width * 72 / RESOLUCION, pagina.height * 72 / RESOLUCION
        doc.new_page(width=ancho, height=alto).insert_image(
            pymupdf.Rect(0, 0, ancho, alto), stream=png.getvalue()
        )
    return {"paginas": doc.page_count}, doc.tobytes(garbage=4, deflate=True)


def de_pdf(datos: bytes, *, formato: str) -> tuple[dict, bytes]:
    """Las imágenes de las páginas de un PDF rasterizado, en `formato` y sin metadatos."""
    paginas = []
    with pymupdf.open(stream=datos, filetype="pdf") as doc:
        for pagina in doc:
            imagenes = pagina.get_images(full=True)
            if len(imagenes) != 1:
                raise ValueError("la página no es una sola imagen")
            pix = pymupdf.Pixmap(doc, imagenes[0][0])
            if pix.alpha:
                pix = pymupdf.Pixmap(pix, 0)
            modo = "L" if pix.n == 1 else "RGB"
            if pix.n not in (1, 3):
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                modo = "RGB"
            paginas.append(Image.frombytes(modo, (pix.width, pix.height), pix.samples))
    salida = io.BytesIO()
    if formato == "jpeg":
        paginas[0].save(salida, "JPEG", quality=90, optimize=True)
    elif formato == "png":
        paginas[0].save(salida, "PNG", optimize=True)
    else:
        paginas[0].save(salida, "TIFF", save_all=True, append_images=paginas[1:], compression="tiff_deflate")
    return {"paginas": len(paginas)}, salida.getvalue()


# Etiquetas de TIFF que describen los píxeles, no su contenido.
ESTRUCTURA_TIFF = {
    256,
    257,
    258,
    259,
    262,
    273,
    277,
    278,
    279,
    282,
    283,
    284,
    296,
    317,
    322,
    323,
    324,
    325,
    338,
    339,
}


def metadatos(datos: bytes) -> dict:
    """Lo que queda en el fichero además de los píxeles, para las comprobaciones."""
    imagen = Image.open(io.BytesIO(datos))
    estructura = {"dpi", "resolution", "compression", "jfif", "jfif_version", "jfif_unit", "jfif_density",
                  "progressive", "progression"}  # fmt: skip
    restos = {k for k in imagen.info if k not in estructura}
    etiquetas = set(imagen.getexif())
    if imagen.format == "TIFF":
        etiquetas -= ESTRUCTURA_TIFF
    if etiquetas:
        restos.add("exif")
    if getattr(imagen, "applist", None):
        restos |= {a for a, _ in imagen.applist if a != "APP0"}
    return {"restos": sorted(restos), "paginas": getattr(imagen, "n_frames", 1)}
