"""Ejecuta el tratamiento de un fichero en un proceso aparte, con límites de memoria y tiempo.

Un fichero malicioso o mal formado puede agotar la memoria, quedarse en un bucle o hacer caer la
biblioteca que lo lee. Así, lo que cae es el proceso hijo, no la aplicación ni el worker. El hijo no
recibe las variables de entorno, donde están las claves, ni puede escribir en ficheros.
"""

import importlib
import json
import logging
import os
import resource
import struct
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_SALIDA_MEMORIA = 3
_SALIDA_FALLO = 1
_MAX_REGISTROS = 50

log = logging.getLogger(__name__)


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
        {
            "funcion": funcion,
            "argumentos": argumentos,
            "memoria": memoria_mb,
            "segundos": segundos,
            "nivel": logging.getLogger("motor").getEffectiveLevel(),
        }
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
        log.info("%s supera el tiempo (%d s)", funcion, segundos)
        raise Limite("tiempo") from None
    if r.returncode == _SALIDA_MEMORIA:
        log.info("%s supera la memoria (%d MB)", funcion, memoria_mb)
        raise Limite("memoria")
    if r.returncode in (-9, -24):  # SIGKILL o SIGXCPU: agotó el tiempo de CPU
        log.info("%s supera el tiempo (%d s)", funcion, segundos)
        raise Limite("tiempo")
    respuesta, binario = _respuesta(r.stdout)
    for nombre, nivel, mensaje in respuesta.get("registros", []):
        logging.getLogger(nombre).log(nivel, "%s", mensaje)
    if r.returncode != 0:
        if "error" in respuesta:
            log.warning("falla %s en el proceso aislado:\n%s", funcion, respuesta["error"])
        else:
            log.warning("termina %s en el proceso aislado con el código %d", funcion, r.returncode)
        raise Limite("fallo")
    if respuesta["binario"]:
        return respuesta["resultado"], binario
    return respuesta["resultado"]


def _respuesta(salida: bytes) -> tuple[dict, bytes]:
    """La cabecera y los bytes que escribe el hijo. Sin cabecera completa (si cae antes), nada."""
    if len(salida) < 4:
        return {}, b""
    (n,) = struct.unpack(">I", salida[:4])
    try:
        return json.loads(salida[4 : 4 + n]), salida[4 + n :]
    except ValueError:
        return {}, b""


class _Recoger(logging.Handler):
    """Guarda lo que registran los módulos del motor en el hijo, para que lo registre el padre."""

    def __init__(self):
        from nucleo.logs import SinDatos

        super().__init__()
        self.setFormatter(SinDatos("{message}", style="{"))
        self.registros = []

    def emit(self, record):
        if len(self.registros) < _MAX_REGISTROS:
            self.registros.append([record.name, record.levelno, self.format(record)])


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
    # Solo lo que registra el motor: las bibliotecas podrían citar el documento en sus mensajes.
    recoger = _Recoger()
    motor = logging.getLogger("motor")
    motor.setLevel(orden["nivel"])
    motor.addHandler(recoger)
    motor.propagate = False
    try:
        modulo, nombre = orden["funcion"].split(":")
        resultado = getattr(importlib.import_module(modulo), nombre)(datos, **orden["argumentos"])
    except MemoryError:
        os._exit(_SALIDA_MEMORIA)
    except Exception:  # noqa: BLE001
        # La traza sin el mensaje, que podría contener parte del documento.
        error = recoger.formatter.formatException(sys.exc_info())
        _responder(salida, {"error": error, "registros": recoger.registros})
        os._exit(_SALIDA_FALLO)
    binario = b""
    if isinstance(resultado, tuple) and len(resultado) == 2 and isinstance(resultado[1], bytes):
        resultado, binario = resultado
    _responder(
        salida, {"resultado": resultado, "binario": bool(binario), "registros": recoger.registros}, binario
    )
    os._exit(0)


def _responder(salida, respuesta: dict, binario: bytes = b"") -> None:
    cabecera = json.dumps(respuesta).encode()
    salida.buffer.write(struct.pack(">I", len(cabecera)) + cabecera + binario)
    salida.flush()
