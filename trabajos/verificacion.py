"""Verificación del PDF resultante antes de entregarlo (ver `motor.verificacion`)."""

import logging

from motor.aislado import Limite, ejecutar
from motor.verificacion import comprobar

from . import restantes, tiempos
from .errores import ErrorProceso
from .models import Trabajo
from .proceso import reglas_del_trabajo

log = logging.getLogger(__name__)


def verificar_pdf(
    resultado: bytes,
    valores: list[str],
    sustitutos: list[str],
    trabajo: Trabajo,
    descartados=(),
    tipos: dict[str, str] | None = None,
) -> dict:
    """Devuelve el informe de verificación, sin valores. Lo que quede se anota (ver `trabajos.restantes`).

    `tipos` relaciona cada valor con su infotipo."""
    configuracion = trabajo.configuracion
    proceso = configuracion["proceso"]
    with tiempos.fase("verificar"):
        try:
            r = ejecutar(
                "motor.verificacion:contenido",
                resultado,
                memoria_mb=proceso["memoria"],
                segundos=proceso["tiempo"],
                idiomas=configuracion["lectura"]["idiomas"],
            )
        except Limite:
            raise ErrorProceso("verificacion_imposible") from None
        if r["imagenes_ilegibles"]:
            raise ErrorProceso("verificacion_imposible")
        fugas = comprobar(
            r["lugares"],
            valores,
            sustitutos=sustitutos,
            detectar=reglas_del_trabajo(trabajo, descartados),
            datos=True,
        )
    informe = {
        "lugares": sorted({lugar for lugar, _texto in r["lugares"]}),
        "paginas_leidas": r["paginas_leidas"],
        "imagenes_leidas": r["imagenes_leidas"],
        "valores": len(valores),
        "fugas": len(fugas),
    }
    restantes.anotar(fugas, valores, tipos, trabajo)
    return informe
