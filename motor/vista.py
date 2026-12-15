"""Imagen de una página del documento tal como se ha leído, para revisar lo detectado. Se ejecuta en el proceso
aislado, como todo lo que abre el documento.

Se prepara igual que al procesarlo (`motor.redaccion.preparar`): así las posiciones de lo detectado coinciden
con la imagen. Nunca se envía el documento al navegador, solo la imagen de la página que se pide.
"""

import pymupdf

from .imagenes import a_pdf
from .redaccion import preparar

RESOLUCION = 110


def pagina(datos: bytes, *, numero: int, imagen: bool = False) -> tuple[dict, bytes]:
    if imagen:
        _info, datos = a_pdf(datos)
    _info, datos = preparar(datos)
    with pymupdf.open(stream=datos, filetype="pdf") as doc:
        if not 0 <= numero < doc.page_count:
            raise ValueError("no existe esa página")
        pix = doc[numero].get_pixmap(dpi=RESOLUCION, alpha=False)
        return {"ancho": pix.width, "alto": pix.height}, pix.tobytes("png")
