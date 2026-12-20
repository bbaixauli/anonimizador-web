"""Conexiones HTTP salientes (LiteLLM) en una red corporativa.

- **Proxy:** httpx usa las variables de entorno `HTTPS_PROXY`, `HTTP_PROXY` y `NO_PROXY`.
- **Certificados:** a las autoridades públicas se añade, si se indica, la de la organización: la que firma el
  certificado de un servidor interno o la de un proxy que inspecciona el tráfico cifrado.
- **Fallos:** `causa` explica por qué no se ha podido conectar. httpx da el mismo `ConnectError` para un nombre
  que no existe, una conexión rechazada o un certificado no válido.
"""

import re
import socket
import ssl
import tempfile
from functools import lru_cache
from pathlib import Path

import certifi
import httpx

_OCULTAS = re.compile(r"[^\s/@]+:[^\s/@]*@")  # usuario:clave@ de una URL


@lru_cache
def contexto_tls(autoridad: str = "") -> ssl.SSLContext:
    contexto = ssl.create_default_context(cafile=certifi.where())
    if autoridad:
        contexto.load_verify_locations(cafile=autoridad)
        # Desde Python 3.13 se exige que los certificados cumplan estrictamente el RFC 5280. Muchas autoridades
        # internas emiten certificados sin alguna extensión obligatoria en ese modo (como el identificador de la
        # clave de la autoridad), que se rechazarían. Se siguen comprobando la cadena, la firma, las fechas y el
        # nombre del servidor. Las conexiones con solo autoridades públicas mantienen el modo estricto.
        contexto.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return contexto


@lru_cache
def fichero_autoridades(autoridad: str = "") -> str:
    """Fichero con las autoridades públicas y, si se indica, la de la organización, para las bibliotecas que
    solo aceptan una ruta (boto3)."""
    if not autoridad:
        return certifi.where()
    with tempfile.NamedTemporaryFile("w", prefix="autoridades-", suffix=".pem", delete=False) as f:
        f.write(Path(certifi.where()).read_text() + "\n" + Path(autoridad).read_text())
    return f.name


def cliente(autoridad: str = "", **opciones) -> httpx.Client:
    return httpx.Client(verify=contexto_tls(autoridad), **opciones)


def _cadena(e: BaseException):
    vistos = set()
    while e is not None and id(e) not in vistos:
        vistos.add(id(e))
        yield e
        e = e.__cause__ or e.__context__


def causa(e: BaseException) -> str:
    """Motivo de un fallo de conexión, sin datos de la petición. Se puede registrar y mostrar."""
    for x in _cadena(e):
        if isinstance(x, ssl.SSLCertVerificationError):
            return f"certificado no válido: {x.verify_message}"
        if isinstance(x, ssl.SSLError):
            return f"fallo de TLS: {x.reason or type(x).__name__}"
        if isinstance(x, socket.gaierror):
            return "no se encuentra el nombre del servidor (DNS)"
        if isinstance(x, ConnectionRefusedError):
            return "conexión rechazada"
        if isinstance(x, httpx.ProxyError):
            # httpx solo indica el código con que responde el proxy, nunca su dirección ni sus credenciales.
            return f"el proxy responde con un error: {_OCULTAS.sub('', str(x))[:80]}"
        if isinstance(x, httpx.ConnectTimeout | TimeoutError):
            return "tiempo agotado al conectar"
        if isinstance(x, httpx.ReadTimeout):
            return "el servidor no responde a tiempo"
        if isinstance(x, OSError) and x.strerror:
            return x.strerror
    # El mensaje de otras excepciones puede incluir la petición o credenciales: solo su tipo.
    return type(e).__name__
