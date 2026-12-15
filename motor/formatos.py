"""Formatos admitidos. Se reconocen por el contenido; la extensión solo distingue entre los de texto plano,
que no tienen ninguna marca propia."""

import codecs
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Formato:
    codigo: str
    clase: str  # pdf, texto o imagen
    extension: str
    tipo: str  # tipo MIME del resultado


FORMATOS = {
    f.codigo: f
    for f in (
        Formato("pdf", "pdf", "pdf", "application/pdf"),
        Formato("txt", "texto", "txt", "text/plain"),
        Formato("csv", "texto", "csv", "text/csv"),
        Formato("md", "texto", "md", "text/markdown"),
        Formato("png", "imagen", "png", "image/png"),
        Formato("jpeg", "imagen", "jpg", "image/jpeg"),
        Formato("tiff", "imagen", "tif", "image/tiff"),
    )
}
EXTENSIONES_TEXTO = {"txt": "txt", "text": "txt", "csv": "csv", "md": "md", "markdown": "md"}
ACEPTA = ".pdf,.txt,.csv,.md,.markdown,.png,.jpg,.jpeg,.tif,.tiff,application/pdf,text/plain,text/csv,image/png,image/jpeg,image/tiff"


class NoEsTexto(ValueError):
    pass


def reconocer(datos: bytes, nombre: str) -> str | None:
    """El formato del fichero, o None si no se admite."""
    if b"%PDF-" in datos[:1024]:
        return "pdf"
    if datos.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if datos.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if datos[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    extension = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
    if extension in EXTENSIONES_TEXTO:
        try:
            decodificar(datos)
        except NoEsTexto:
            return None
        return EXTENSIONES_TEXTO[extension]
    return None


# Controles que no aparecen en un texto: todos los C0 salvo tabulador y saltos, y los C1.
_CONTROLES = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")


def decodificar(datos: bytes) -> tuple[str, str]:
    """El texto y su codificación: UTF-8 o UTF-16 con BOM, UTF-8 o, si no, Windows-1252, la habitual en los
    ficheros creados en Windows en castellano. Lanza `NoEsTexto` si contiene controles: no es texto."""
    for bom, codificacion in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if datos.startswith(bom):
            break
    else:
        codificacion = "utf-8"
    candidatas = [codificacion] if codificacion != "utf-8" else ["utf-8", "cp1252"]
    for c in candidatas:
        try:
            texto = datos.decode(c)
        except UnicodeDecodeError:
            continue
        if _CONTROLES.search(texto.lstrip("﻿")):
            raise NoEsTexto
        return texto, c
    raise NoEsTexto


def codificar(texto: str, codificacion: str) -> tuple[bytes, str]:
    """En la codificación original si se puede; si un sustituto no cabe en ella, en UTF-8 con BOM."""
    try:
        return texto.encode(codificacion), codificacion
    except UnicodeEncodeError:
        return texto.encode("utf-8-sig"), "utf-8-sig"
