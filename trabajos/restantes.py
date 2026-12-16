"""Datos detectados que la verificación vuelve a encontrar en el resultado.

Según la configuración del trabajo, el documento no se entrega o se entrega con un aviso y la lista de esos
datos, que se guarda cifrada con el resultado: así quien lo recibe decide si le basta. Lo leído con OCR se
compara admitiendo erratas, así que algún dato de la lista puede ser un falso aviso.
"""

import logging
from contextvars import ContextVar

from .errores import ErrorProceso
from .models import Trabajo

log = logging.getLogger(__name__)

_actual: ContextVar[dict | None] = ContextVar("restantes", default=None)


def empezar() -> dict:
    """Empieza a reunir los datos que quedan en el documento que se procesa ahora."""
    restantes: dict = {}
    _actual.set(restantes)
    return restantes


def terminar() -> None:
    _actual.set(None)


def describir(fugas: list[dict], valores: list[str], tipos: dict[str, str] | None) -> list[dict]:
    """Las fugas con el tipo y la longitud de cada dato, para el log. Nunca el valor."""
    tipos = tipos or {}
    return [
        {
            "lugar": f["lugar"],
            "infotipo": tipos.get(valores[f["valor"]], "?"),
            "longitud": len(valores[f["valor"]]),
        }
        if "valor" in f
        else {"lugar": f["lugar"], "infotipo": f["infotipo"]}
        for f in fugas
    ]


def anotar(fugas: list[dict], valores: list[str], tipos: dict[str, str] | None, trabajo: Trabajo) -> None:
    """Registra las fugas en el log sin valores y, si el trabajo no admite entregar con aviso, lo impide."""
    if not fugas:
        return
    log.warning("la verificación encuentra %s fugas: %s", len(fugas), describir(fugas, valores, tipos))
    restantes = _actual.get()
    if restantes is None or trabajo.configuracion["proceso"].get("verificacion", "avisar") != "avisar":
        raise ErrorProceso("verificacion_fallo")
    tipos = tipos or {}
    for f in fugas:
        dato = valores[f["valor"]] if "valor" in f else f.get("dato", "")
        infotipo = tipos.get(dato, "") if "valor" in f else f["infotipo"]
        lugares = restantes.setdefault((dato, infotipo), [])
        if f["lugar"] not in lugares:
            lugares.append(f["lugar"])


def lista(restantes: dict) -> list[dict]:
    """Lo que se guarda con el resultado y se muestra a quien lo recibe."""
    return [{"dato": d, "infotipo": i, "lugares": lugares} for (d, i), lugares in restantes.items()]
