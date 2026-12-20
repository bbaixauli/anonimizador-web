"""Semáforo común a todos los procesos, en Redis: limita cuántos hacen algo a la vez en toda la instalación.

Cada puesto ocupado caduca solo al cabo de `plazo` segundos. Así, si el proceso que lo tenía muere sin
devolverlo, queda libre sin intervención. Si Redis no responde, no se limita: es preferible a dejar todos
los documentos esperando.
"""

import logging
import random
import time
import uuid
from contextlib import contextmanager

import redis

from . import contadores

log = logging.getLogger(__name__)
PREFIJO = "semaforo:"

# Quita los puestos vencidos y ocupa uno si queda alguno libre. El reloj es el de Redis, común a todos.
_OCUPAR = """
local t = redis.call('TIME')
local ahora = tonumber(t[1]) + tonumber(t[2]) / 1000000
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ahora)
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[1]) then
    redis.call('ZADD', KEYS[1], ahora + tonumber(ARGV[2]), ARGV[3])
    redis.call('EXPIRE', KEYS[1], math.ceil(tonumber(ARGV[2])) + 60)
    return 1
end
return 0
"""


class SinPuesto(Exception):
    """No ha quedado ningún puesto libre en el tiempo máximo de espera."""


def ocupados(nombre: str) -> int:
    """Puestos ocupados ahora, incluidos los vencidos que aún no se han quitado."""
    try:
        return contadores.conexion().zcard(PREFIJO + nombre)
    except redis.RedisError:
        return 0


@contextmanager
def puesto(nombre: str, maximo: int, *, plazo: float, espera: float):
    """Ocupa un puesto de los `maximo` del semáforo `nombre` mientras dura el bloque. Devuelve los segundos
    que ha esperado. Con `maximo` 0 no hay límite. Lanza `SinPuesto` si pasan `espera` segundos sin puesto.
    """
    if maximo <= 0:
        yield 0.0
        return
    clave, ficha, inicio, pausa = PREFIJO + nombre, uuid.uuid4().hex, time.monotonic(), 0.05
    try:
        ocupar = contadores.conexion().register_script(_OCUPAR)
        while not ocupar(keys=[clave], args=[maximo, plazo, ficha]):
            if time.monotonic() - inicio > espera:
                raise SinPuesto(nombre)
            time.sleep(pausa * random.uniform(0.5, 1.5))  # sin que todos pregunten a la vez
            pausa = min(pausa * 2, 1.0)
    except redis.RedisError as e:
        log.warning("semáforo %s sin Redis (%s): se sigue sin límite", nombre, type(e).__name__)
        ficha = None
    try:
        yield time.monotonic() - inicio
    finally:
        if ficha:
            try:
                contadores.conexion().zrem(clave, ficha)
            except redis.RedisError as e:
                log.warning("no se puede liberar el semáforo %s: %s", nombre, type(e).__name__)
