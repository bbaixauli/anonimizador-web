"""Lectura de PDF. Se ejecuta en un proceso aparte: ver `motor.aislado`."""

import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)  # los mensajes de MuPDF pueden citar el contenido
pymupdf.TOOLS.mupdf_display_warnings(False)


def analizar(datos: bytes) -> dict:
    """Comprobaciones previas a aceptar un PDF.

    Devuelve `{"problema": código}` si no se puede tratar (cifrado, dañado, sin páginas o sin contenido)
    o `{"paginas": n, "reparado": bool}`.
    """
    try:
        doc = pymupdf.open(stream=datos, filetype="pdf")
    except (pymupdf.FileDataError, RuntimeError, ValueError):
        return {"problema": "danado"}
    with doc:
        # Un PDF que solo restringe permisos se abre sin contraseña; uno con contraseña de apertura, no.
        if doc.needs_pass:
            return {"problema": "cifrado"}
        if doc.page_count == 0:
            return {"problema": "vacio"}
        try:
            contenido = any(_tiene_contenido(p) for p in doc)
        except RuntimeError:
            return {"problema": "danado"}
        if not contenido:
            return {"problema": "vacio"}
        return {"paginas": doc.page_count, "reparado": doc.is_repaired}


def _tiene_contenido(pagina: pymupdf.Page) -> bool:
    return bool(
        pagina.get_text("text").strip()
        or pagina.get_images()
        or pagina.get_drawings()
        or next(pagina.widgets(), None)
        or next(pagina.annots(), None)
    )
