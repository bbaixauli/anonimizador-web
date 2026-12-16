"""Datos de la aplicación que muestran todas las páginas."""

import tomllib
from functools import cache

from django.conf import settings
from django.urls import reverse

from . import apariencia


@cache
def version() -> str:
    with open(settings.BASE_DIR / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def aplicacion(request) -> dict:
    datos = apariencia.vigente()
    imagenes = {clave: f"{reverse('imagen', args=[clave])}?v={v}" for clave, v in datos["imagenes"].items()}
    return {
        "version": version(),
        "apariencia": datos["valores"],
        "tema": datos["version"],
        "imagenes": imagenes,
    }
