"""Contadores para las métricas, comunes a todos los procesos web y workers. Solo cifras: nunca contenido ni nombres.

Se guardan en Redis: cada proceso suma lo suyo y `/metricas/` lee el total. Si Redis no responde se pierde esa
cifra, pero el proceso sigue: las métricas nunca deben hacer fallar un documento.
"""

import logging
from functools import cache

import redis
from django.conf import settings

log = logging.getLogger(__name__)
PREFIJO = "metricas:"


@cache
def conexion() -> redis.Redis:
    """Conexión de este proceso. redis-py abre otra si el proceso se ha bifurcado (los workers de Celery)."""
    return redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2, socket_connect_timeout=2)


def sumar(grupo: str, valores: dict[str, float]) -> None:
    if not valores:
        return
    try:
        p = conexion().pipeline(transaction=False)
        for campo, valor in valores.items():
            p.hincrbyfloat(PREFIJO + grupo, campo, valor)
        p.execute()
    except redis.RedisError as e:
        log.warning("no se puede anotar una métrica: %s", type(e).__name__)


def leer(grupo: str) -> dict[str, float]:
    try:
        return {k.decode(): float(v) for k, v in conexion().hgetall(PREFIJO + grupo).items()}
    except redis.RedisError as e:
        log.warning("no se pueden leer las métricas: %s", type(e).__name__)
        return {}


def medir(grupo: str, nombre: str, segundos: float) -> None:
    """Una observación de una duración: se publica como resumen de Prometheus (suma y número)."""
    sumar(grupo, {f"{nombre}:segundos": segundos, f"{nombre}:n": 1})


def contar(grupo: str, nombre: str, n: float = 1) -> None:
    sumar(grupo, {nombre: n})
