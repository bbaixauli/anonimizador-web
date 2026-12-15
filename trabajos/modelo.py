"""Acceso al modelo de lenguaje con la configuración fijada en el trabajo."""

import logging
from collections.abc import Callable

import httpx
from django.conf import settings

from motor import red
from motor.deteccion import Deteccion
from motor.llm import DetectorLLM, ErrorLLM, Modelo, Uso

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
            Modelo(c, p["deteccion"], intentos=p["intentos"]),
            tamano=p["fragmento"],
            solape=min(200, p["fragmento"] // 4),
            infotipos=infotipos,
            concurrencia=p["concurrencia"],
        )
        try:
            return detector.detectar(texto, avanzar)
        except ErrorLLM as e:
            raise traducir(e) from None  # sin la causa: puede contener parte del texto
