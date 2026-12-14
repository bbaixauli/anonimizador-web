"""Cifrado del contenido antes de guardarlo. La clave está en el entorno, nunca en la base de datos.

Formato: versión (1 byte), identificador de la clave (4), número de un solo uso (12) y AES-256-GCM.
"""

import os
from functools import cache
from hashlib import sha256

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

VERSION = b"\x01"


class ErrorCifrado(Exception):
    """El contenido está alterado o se cifró con una clave que ya no está configurada."""


@cache
def _claves(textos: tuple[str, ...]) -> dict[bytes, AESGCM]:
    if not textos or min(map(len, textos)) < 32:
        raise ImproperlyConfigured("CLAVES_CIFRADO debe contener claves de al menos 32 caracteres")
    claves = {}
    for t in textos:
        clave = sha256(b"anonimizador:" + t.encode()).digest()
        claves[sha256(clave).digest()[:4]] = AESGCM(clave)
    return claves


def cifrar(datos: bytes, contexto: str) -> bytes:
    """`contexto` identifica a qué pertenecen los datos: no se podrán descifrar como si fueran de otro sitio."""
    ident, clave = next(iter(_claves(tuple(settings.CLAVES_CIFRADO)).items()))  # la primera es la vigente
    unico = os.urandom(12)
    return VERSION + ident + unico + clave.encrypt(unico, datos, contexto.encode())


def descifrar(cifrado: bytes, contexto: str) -> bytes:
    cifrado = bytes(cifrado)
    clave = _claves(tuple(settings.CLAVES_CIFRADO)).get(cifrado[1:5])
    if cifrado[:1] != VERSION or clave is None:
        raise ErrorCifrado("clave o formato desconocidos")
    try:
        return clave.decrypt(cifrado[5:17], cifrado[17:], contexto.encode())
    except InvalidTag as e:
        raise ErrorCifrado("contenido alterado") from e
