"""Formatos admitidos. Se reconocen por el contenido; la extensión solo distingue entre los de texto plano,
que no tienen ninguna marca propia."""

import codecs
import io
import re
import zipfile
from dataclasses import dataclass


@dataclass(frozen=True)
class Formato:
    codigo: str
    clase: str  # pdf, texto, imagen u ofimatica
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
        Formato(
            "docx",
            "ofimatica",
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        Formato(
            "pptx",
            "ofimatica",
            "pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        Formato(
            "xlsx",
            "ofimatica",
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    )
}
EXTENSIONES_TEXTO = {"txt": "txt", "text": "txt", "csv": "csv", "md": "md", "markdown": "md"}
ACEPTA = (
    ".pdf,.docx,.pptx,.xlsx,.txt,.csv,.md,.markdown,.png,.jpg,.jpeg,.tif,.tiff,application/pdf,text/plain,text/csv,"
    "image/png,image/jpeg,image/tiff,application/vnd.openxmlformats-officedocument.wordprocessingml.document,"
    "application/vnd.openxmlformats-officedocument.presentationml.presentation,"
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)
MAXIMO_TIPOS = 1024**2  # tamaño de `[Content_Types].xml` que se lee para reconocer un documento de Office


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
    if datos.startswith(b"PK\x03\x04"):
        # Por el tipo de su parte principal: un documento puede llevar dentro otro de otra clase, como la hoja
        # de cálculo de un gráfico.
        m = _PRINCIPAL.search(_tipos_office(datos))
        return _CLASES_OFFICE.get(m.group(1).decode()) if m else None
    # Uno cifrado se reconoce por la extensión: se rechaza al analizarlo, con un motivo que se entiende.
    if datos.startswith(b"\xd0\xcf\x11\xe0"):
        return {
            "docx": "docx",
            "dotx": "docx",
            "pptx": "pptx",
            "ppsx": "pptx",
            "potx": "pptx",
            "xlsx": "xlsx",
            "xltx": "xlsx",
        }.get(extension)
    if extension in EXTENSIONES_TEXTO:
        try:
            decodificar(datos)
        except NoEsTexto:
            return None
        return EXTENSIONES_TEXTO[extension]
    return None


_PRINCIPAL = re.compile(
    rb'ContentType="application/vnd\.(?:openxmlformats-officedocument\.|ms-)(\w+)\.[\w.]*main\+xml"'
)
_CLASES_OFFICE = {
    "wordprocessingml": "docx",
    "word": "docx",
    "presentationml": "pptx",
    "powerpoint": "pptx",
    "spreadsheetml": "xlsx",
    "excel": "xlsx",
}


def _tipos_office(datos: bytes) -> bytes:
    """`[Content_Types].xml` de un paquete de Office, o nada. Solo se lee esa parte, si es pequeña."""
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as z:
            info = z.getinfo("[Content_Types].xml")
            return z.read(info) if info.file_size <= MAXIMO_TIPOS else b""
    except (KeyError, zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError):
        return b""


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
