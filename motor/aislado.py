"""Ejecuta el tratamiento de un fichero en un proceso aparte, con límites de memoria y tiempo.

Un fichero malicioso o mal formado puede agotar la memoria, quedarse en un bucle o hacer caer la
biblioteca que lo lee. Así, lo que cae es el proceso hijo, no la aplicación ni el worker. El hijo no
recibe las variables de entorno, donde están las claves, ni puede escribir en ficheros.
"""

import importlib
import json
import os
import resource
import struct
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_SALIDA_MEMORIA = 3


class Limite(Exception):
    """El tratamiento no ha terminado. `motivo`: memoria, tiempo o fallo."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


def ejecutar(funcion: str, datos: bytes, *, memoria_mb: int, segundos: int, **argumentos):
    """Llama a `funcion` («modulo:nombre») con los datos y los argumentos, que deben poder ir en JSON.

    Devuelve lo que devuelva la función, que también debe poder ir en JSON, o un par con eso y unos bytes,
    como un fichero generado.
    """
    orden = json.dumps(
        {"funcion": funcion, "argumentos": argumentos, "memoria": memoria_mb, "segundos": segundos}
    )
    entrada = struct.pack(">I", len(orden)) + orden.encode() + datos
    entorno = {"PATH": os.defpath, "LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run(
            [sys.executable, "-c", "from motor.aislado import principal; principal()"],
            input=entrada,
            capture_output=True,
            cwd=RAIZ,
            env=entorno,
            timeout=segundos + 5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise Limite("tiempo") from None
    if r.returncode == _SALIDA_MEMORIA:
        raise Limite("memoria")
    if r.returncode in (-9, -24):  # SIGKILL o SIGXCPU: agotó el tiempo de CPU
        raise Limite("tiempo")
    if r.returncode != 0:
        raise Limite("fallo")
    (n,) = struct.unpack(">I", r.stdout[:4])
    respuesta = json.loads(r.stdout[4 : 4 + n])
    if respuesta.get("binario"):
        return respuesta["resultado"], r.stdout[4 + n :]
    return respuesta["resultado"]


def _limitar(memoria_mb: int, segundos: int) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (memoria_mb * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (segundos, segundos + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def principal() -> None:
    """Punto de entrada del proceso hijo."""
    entrada = sys.stdin.buffer.read()
    (n,) = struct.unpack(">I", entrada[:4])
    orden = json.loads(entrada[4 : 4 + n])
    datos = entrada[4 + n :]
    del entrada
    _limitar(orden["memoria"], orden["segundos"])
    # Lo que escriban las bibliotecas va a la salida de errores, que se descarta: la normal es la respuesta.
    salida = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    try:
        modulo, nombre = orden["funcion"].split(":")
        resultado = getattr(importlib.import_module(modulo), nombre)(datos, **orden["argumentos"])
    except MemoryError:
        os._exit(_SALIDA_MEMORIA)
    except Exception:  # noqa: BLE001
        # Sin el mensaje: podría contener parte del documento.
        os._exit(1)
    binario = b""
    if isinstance(resultado, tuple) and len(resultado) == 2 and isinstance(resultado[1], bytes):
        resultado, binario = resultado
    cabecera = json.dumps({"resultado": resultado, "binario": bool(binario)}).encode()
    salida.buffer.write(struct.pack(">I", len(cabecera)) + cabecera + binario)
    salida.flush()
    os._exit(0)
