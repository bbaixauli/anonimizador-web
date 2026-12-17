"""Acceso al modelo de lenguaje con la configuración fijada en el trabajo."""

import logging
from collections.abc import Callable

import httpx
from django.conf import settings

from motor import red
from motor.deteccion import Deteccion
from motor.llm import DetectorLLM, ErrorLLM, Modelo, Uso, parametros

from .errores import ErrorProceso

log = logging.getLogger(__name__)


def cliente(espera: float) -> httpx.Client:
    if not settings.LITELLM_BASE_URL:
        raise ErrorProceso("modelo_sin_configurar")
    return red.cliente(
        settings.CERTIFICADO_CA,
        base_url=f"{settings.LITELLM_BASE_URL}/",
        headers=settings.LITELLM_CABECERAS,
        timeout=httpx.Timeout(espera, connect=10),
    )


def traducir(e: ErrorLLM) -> ErrorProceso:
    """Motivo que se muestra a la persona. Solo se reintenta el trabajo si el modelo no está disponible."""
    log.warning("fallo del modelo: %s", e)
    if e.conexion:
        return ErrorProceso("modelo_no_disponible", reintentable=True)
    return ErrorProceso("modelo_respuesta" if e.pasajero else "modelo_rechaza")


def detectar(
    texto: str, configuracion: dict, infotipos: dict[str, str], avanzar: Callable[[float], None]
) -> tuple[list[Deteccion], Uso]:
    """Datos que encuentra el modelo. `infotipos` relaciona cada nombre con su descripción."""
    p = configuracion["modelo"]
    if not p["deteccion"]:
        raise ErrorProceso("modelo_sin_configurar")
    with cliente(p["espera"]) as c:
        detector = DetectorLLM(
            Modelo(c, p["deteccion"], intentos=p["intentos"], parametros=parametros(p.get("adicionales"))),
            tamano=p["fragmento"],
            solape=min(200, p["fragmento"] // 4),
            infotipos=infotipos,
            concurrencia=p["concurrencia"],
        )
        try:
            hallazgos, uso = detector.detectar(texto, avanzar)
        except ErrorLLM as e:
            raise traducir(e) from None  # sin la causa: puede contener parte del texto
    registrar(uso)
    return hallazgos, uso


def registrar(uso: Uso) -> None:
    """Cifras de la detección para el log: sirven para saber si el tiempo se va en el modelo."""
    if not uso.llamadas:
        return
    log.info(
        "detección: %s peticiones, %s reintentos, %s tokens de entrada y %s de salida (%s de media por "
        "petición, %s de razonamiento); cada petición tarda %.1f s de media y %.1f s como máximo",
        uso.llamadas, uso.reintentos, uso.tokens_entrada, uso.tokens_salida, uso.tokens_salida // uso.llamadas,
        uso.tokens_razonamiento, sum(uso.latencias) / len(uso.latencias), max(uso.latencias),
    )  # fmt: skip
    if uso.tokens_razonamiento:
        log.warning(
            "el modelo de detección razona (%s tokens): es más lento y no mejora la detección. Prueba a quitarlo "
            "con los parámetros adicionales del modelo (Configuración > Modelo de lenguaje)",
            uso.tokens_razonamiento,
        )
