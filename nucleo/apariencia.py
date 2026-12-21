"""Apariencia configurada en la administración: las variables CSS del tema y los textos de la página.

El CSS se genera solo con valores validados (colores #RRGGBB y listas de tipos de letra): nunca se acepta
CSS escrito a mano. Se sirve aparte (`tema.css`), porque la política de contenido no admite estilos en la
página, con una versión en la dirección para que el navegador lo conserve hasta que cambie.
"""

import hashlib
import logging
import re

from django.core.cache import cache
from django.db import DatabaseError
from redis.exceptions import RedisError

from parametros.models import Imagen
from parametros.secciones import Apariencia
from parametros.valores import leer

from .contraste import HEX

log = logging.getLogger(__name__)
CLAVE = "apariencia"
IMAGENES = ("logo", "favicon")
PILA = re.compile(r'^[A-Za-z0-9 ,"\'-]+$')
VARIABLES = {
    **{c: "--color-" + c.replace("_", "-") for c in Apariencia.COLORES},
    "fuente": "--fuente",
    "fuente_mono": "--fuente-mono",
}
OSCURAS = {c: "--color-" + c.removeprefix("oscuro_").replace("_", "-") for c in Apariencia.COLORES_OSCUROS}


def _version(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()[:12]


def _datos(valores: dict, imagenes: dict | None = None) -> dict:
    hoja = css(valores)
    return {"valores": valores, "css": hoja, "version": _version(hoja.encode()), "imagenes": imagenes or {}}


def vigente() -> dict:
    """Los valores de la sección «Apariencia», con su CSS, su versión y la de cada imagen. Se guardan en la
    caché.

    Si no se pueden leer (por ejemplo, en la página de error con la base de datos caída), los de por defecto.
    """
    try:
        if (datos := cache.get(CLAVE)) is None:
            imagenes = {
                clave: _version(bytes(d)) for clave, d in Imagen.objects.values_list("clave", "datos")
            }
            datos = _datos(vars(leer("apariencia")), imagenes)
            cache.set(CLAVE, datos, 300)
    except (DatabaseError, OSError, RedisError) as e:  # la base de datos o la caché no responden
        log.warning("no se puede leer la apariencia: %s", type(e).__name__)
        datos = _datos({k: c.initial for k, c in Apariencia.base_fields.items()})
    return datos


def olvidar() -> None:
    cache.delete(CLAVE)


def css(valores: dict) -> str:
    defectos = {k: c.initial for k, c in Apariencia.base_fields.items()}

    def declaraciones(variables: dict, sangria: str) -> list[str]:
        lineas = []
        for campo, variable in variables.items():
            valor = valores.get(campo, "")
            patron = PILA if campo.startswith("fuente") else HEX
            if not patron.match(valor or ""):  # no debería pasar: el formulario ya lo valida
                valor = defectos[campo]
            lineas.append(f"{sangria}{variable}: {valor};")
        return lineas

    hoja = ":root {\n  color-scheme: light;\n" + "\n".join(declaraciones(VARIABLES, "  ")) + "\n}\n"
    if valores.get("modo_oscuro") == "sistema":
        # Los controles del navegador también en oscuro, y el rojo de peligro al pasar se aclara.
        oscuras = [
            "    color-scheme: dark;",
            *declaraciones(OSCURAS, "    "),
            "    --color-peligro-oscuro: color-mix(in srgb, var(--color-error) 75%, #ffffff);",
        ]
        hoja += "@media (prefers-color-scheme: dark) {\n  :root {\n" + "\n".join(oscuras) + "\n  }\n}\n"
    return hoja
