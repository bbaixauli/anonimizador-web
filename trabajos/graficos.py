"""Firmas, logos y sellos que se ocultan (#170).

Cada uno se oculta como una zona dibujada al revisar (`motor.redaccion.ZONA`): se elimina todo lo que hay debajo y
se tapa con negro. Si el trabajo pide revisión, se proponen marcados y su propietario decide cuáles se ocultan.

Cada gráfico es `{"clase": ..., "pagina": n, "caja": [x0, y0, x1, y1]}`, con la caja en la página sin girar, como
las coordenadas de `motor.extraccion`.
"""

from django.utils.translation import gettext_lazy as _

FIRMA = "firma"
NOMBRES = {FIRMA: _("Firma")}


def detectar(info: dict, salida: dict) -> list[dict]:
    """Los gráficos que se ocultan según las opciones elegidas. `info` es lo que devuelve
    `motor.redaccion.preparar`."""
    graficos = []
    if salida.get("anonimizar_firmas"):
        graficos += [{"clase": FIRMA, "pagina": f[0], "caja": f[1:]} for f in info.get("firmas", ())]
    return graficos


def zonas(graficos: list[dict]) -> list[list]:
    """Como las zonas dibujadas al revisar: `[página, x0, y0, x1, y1]`."""
    return [[g["pagina"], *g["caja"]] for g in graficos]
