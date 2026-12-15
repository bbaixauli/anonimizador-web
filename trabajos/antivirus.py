"""Análisis con ClamAV (clamd) mediante INSTREAM. Se activa con la variable de entorno CLAMAV=servidor:puerto."""

import socket
import struct

from django.conf import settings

TROZO = 64 * 1024


class NoDisponible(Exception):
    """No se ha podido analizar: el fichero no se acepta."""


def activo() -> bool:
    return bool(settings.CLAMAV)


def analizar(datos: bytes, espera: float = 120) -> str | None:
    """Devuelve el nombre de la amenaza encontrada, o None si el fichero está limpio."""
    servidor, _, puerto = settings.CLAMAV.rpartition(":")
    try:
        with socket.create_connection((servidor, int(puerto)), timeout=espera) as s:
            s.sendall(b"zINSTREAM\0")
            for i in range(0, len(datos), TROZO):
                trozo = datos[i : i + TROZO]
                s.sendall(struct.pack(">I", len(trozo)) + trozo)
            s.sendall(struct.pack(">I", 0))
            respuesta = b""
            while not respuesta.endswith(b"\0") and (parte := s.recv(4096)):
                respuesta += parte
    except (OSError, ValueError) as e:
        raise NoDisponible from e
    texto = respuesta.rstrip(b"\0").decode(errors="replace").strip()
    # «stream: OK», «stream: Eicar-Signature FOUND» o «INSTREAM size limit exceeded. ERROR»
    if texto.endswith(" OK"):
        return None
    if texto.endswith(" FOUND"):
        return texto.removeprefix("stream:").removesuffix("FOUND").strip()
    raise NoDisponible(texto[:100])


def responde(espera: float = 3) -> bool:
    servidor, _, puerto = settings.CLAMAV.rpartition(":")
    try:
        with socket.create_connection((servidor, int(puerto)), timeout=espera) as s:
            s.sendall(b"zPING\0")
            return s.recv(16).rstrip(b"\0") == b"PONG"
    except (OSError, ValueError):
        return False
