"""Modelos que ofrece el servidor LiteLLM, para elegirlos en la configuración en vez de escribir su nombre."""

import logging

import httpx
from django.conf import settings
from django.core.cache import cache
from django.utils.translation import gettext as _
from redis.exceptions import RedisError

from motor import red

log = logging.getLogger(__name__)

CLAVE = "modelos_litellm"
DURACION = 60  # segundos: la lista cambia poco y la página no debe esperar al servidor en cada visita
DURACION_FALLO = 30
ESPERA = 5


def disponibles() -> list[dict] | None:
    """Cada modelo como {"nombre", "vision", "razonamiento"}; los dos últimos, None si LiteLLM no lo sabe.

    None si no hay servidor configurado o no se puede obtener la lista: entonces se escribe el nombre.
    """
    if not settings.LITELLM_BASE_URL:
        return None
    try:
        guardada = cache.get(CLAVE)
    except RedisError:
        guardada = None
    if guardada is not None:
        return guardada or None  # una lista vacía marca un fallo reciente
    lista = _pedir()
    try:
        cache.set(CLAVE, lista or [], DURACION if lista else DURACION_FALLO)
    except RedisError:
        pass
    return lista


def olvidar() -> None:
    try:
        cache.delete(CLAVE)
    except RedisError:
        pass


def _pedir() -> list[dict] | None:
    try:
        with red.cliente(
            settings.CERTIFICADO_CA,
            headers=settings.LITELLM_CABECERAS,
            timeout=httpx.Timeout(ESPERA, connect=3),
        ) as c:
            r = c.get(f"{settings.LITELLM_BASE_URL}/models")
            r.raise_for_status()
            nombres = sorted({m["id"] for m in r.json()["data"] if isinstance(m.get("id"), str)})
            info = _info(c)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, AttributeError) as e:
        log.info("no se puede obtener la lista de modelos de LiteLLM: %s", red.causa(e))
        return None
    return [
        {
            "nombre": n,
            "vision": info.get(n, {}).get("supports_vision"),
            "razonamiento": info.get(n, {}).get("supports_reasoning"),
        }
        for n in nombres
    ] or None


def _info(c: httpx.Client) -> dict[str, dict]:
    """Lo que LiteLLM sabe de cada modelo. El proxy puede no ofrecerlo, o no a esta clave."""
    try:
        r = c.get(f"{settings.LITELLM_BASE_URL}/model/info")
        r.raise_for_status()
        return {
            m["model_name"]: m.get("model_info") or {}
            for m in r.json().get("data", [])
            if isinstance(m, dict) and isinstance(m.get("model_name"), str)
        }
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return {}


def opciones(lista: list[dict], actual: str, *, vision: bool = False) -> list[tuple[str, str]]:
    """Opciones del desplegable. El valor guardado se mantiene aunque el servidor ya no lo ofrezca."""
    elegibles = [("", _("— Ninguno —"))]
    for m in lista:
        notas = []
        if m["razonamiento"]:
            notas.append(_("razona: lento"))
        if vision and m["vision"]:
            notas.append(_("lee imágenes"))
        elif vision and m["vision"] is False:
            notas.append(_("no lee imágenes"))
        elegibles.append((m["nombre"], f"{m['nombre']} ({', '.join(notas)})" if notas else m["nombre"]))
    if actual and actual not in {m["nombre"] for m in lista}:
        elegibles.append((actual, _("%(modelo)s (LiteLLM ya no lo ofrece)") % {"modelo": actual}))
    return elegibles
