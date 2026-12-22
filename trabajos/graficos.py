"""Firmas, logos y sellos que se ocultan (#170).

Cada uno se oculta como una zona dibujada al revisar (`motor.redaccion.ZONA`): se elimina todo lo que hay debajo y
se tapa con negro. Si el trabajo pide revisión, se proponen marcados y su propietario decide cuáles se ocultan.

- Las firmas electrónicas visibles se conocen sin modelo: son los recuadros de los campos de firma
  (`motor.redaccion.preparar`).
- Las imágenes incrustadas se clasifican con el modelo con visión (`motor.graficos`), una vez cada imagen
  distinta.
- En las páginas escaneadas, el modelo da cajas aproximadas, que se ajustan a la tinta y se amplían con un
  margen: es preferible tapar algo de más.

Un logo parecido a uno de los permitidos (`parametros.models.LogoPermitido`) no se oculta.

Cada gráfico es `{"clase": ..., "pagina": n, "caja": [x0, y0, x1, y1]}`, con la caja en la página sin girar, como
las coordenadas de `motor.extraccion`.
"""

import logging
from collections.abc import Callable

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from motor import graficos as motor
from motor.llm import ErrorLLM, Uso

from . import modelo

log = logging.getLogger(__name__)

FIRMA, LOGO, SELLO = "firma", "logo", "sello"
NOMBRES = {FIRMA: _("Firma"), LOGO: _("Logo"), SELLO: _("Sello")}
OPCIONES = {"anonimizar_firmas": FIRMA, "anonimizar_logos": LOGO, "anonimizar_sellos": SELLO}


def con_vision(configuracion: dict) -> bool:
    """Hay un modelo con visión con el que clasificar las imágenes."""
    return bool(configuracion["modelo"].get("vision")) and bool(settings.LITELLM_BASE_URL)


def pedidos(salida: dict) -> set[str]:
    return {clase for opcion, clase in OPCIONES.items() if salida.get(opcion)}


def _dentro(caja, otras) -> bool:
    """La caja está dentro de alguna de las otras, en la misma página."""
    p, x0, y0, x1, y1 = caja
    return any(
        q == p and a0 <= x0 + 1 and b0 <= y0 + 1 and x1 - 1 <= a1 and y1 - 1 <= b1
        for q, a0, b0, a1, b1 in otras
    )


def detectar(
    datos: bytes, info: dict, salida: dict, configuracion: dict, aislado: Callable
) -> tuple[list[dict], list[str], Uso]:
    """Los gráficos que se ocultan según las opciones elegidas, los avisos y el uso del modelo.

    `info` es lo que devuelve `motor.redaccion.preparar` y `aislado`, la forma de ejecutar una función del motor
    en el proceso aislado.
    """
    clases, avisos, uso = pedidos(salida), [], Uso()
    graficos = []
    firmas = [list(f) for f in info.get("firmas", ())] if FIRMA in clases else []
    graficos += [{"clase": FIRMA, "pagina": f[0], "caja": f[1:]} for f in firmas]
    if not clases:
        return graficos, avisos, uso
    if not con_vision(configuracion):
        return graficos, ["graficos_sin_vision"], uso
    resumen, imagenes = aislado("motor.graficos:imagenes", datos, "documento_no_valido")
    if resumen["omitidas"]:
        avisos.append("graficos_omitidos")
    # Lo que ya está dentro de un recuadro de firma se oculta con él.
    imagenes = [i for i in imagenes if not all(_dentro(c, firmas) for c in i["cajas"])]
    escaneadas = resumen["escaneadas"]
    if len(escaneadas) > motor.MAXIMO_PAGINAS:
        avisos.append("graficos_omitidos")
        escaneadas = escaneadas[: motor.MAXIMO_PAGINAS]
    if not imagenes and not escaneadas:
        return graficos, list(dict.fromkeys(avisos)), uso
    permitidos = permitidas() if LOGO in clases else []
    p = configuracion["modelo"]
    cliente = modelo.cliente(p["espera"])
    try:
        lector = modelo.modelo(cliente, "vision", p["vision"], p, p.get("adicionales_vision"))
        for imagen in imagenes:
            clase = motor.clasificar(lector, imagen["imagen"], uso)
            if clase == LOGO and motor.parecida(imagen["huella"], permitidos):
                continue
            if clase in clases:
                graficos += [{"clase": clase, "pagina": c[0], "caja": c[1:]} for c in imagen["cajas"]]
        for n in escaneadas:
            graficos += _en_escaneada(datos, n, clases, permitidos, lector, uso, aislado)
    except ErrorLLM as e:
        # Lo encontrado hasta el fallo se oculta; el resto queda para quien revisa el resultado.
        log.warning("falla el modelo con visión al buscar firmas, logos o sellos: %s", e)
        avisos.append("graficos_fallo")
    finally:
        cliente.close()
    return graficos, list(dict.fromkeys(avisos)), uso


def _en_escaneada(datos, n, clases, permitidos, lector, uso, aislado) -> list[dict]:
    """En una página escaneada, el modelo da cajas aproximadas, que se ajustan a la tinta con margen."""
    imagen = aislado("motor.graficos:pagina", datos, "documento_no_valido", pagina=n)["imagen"]
    elegidos = [(clase, caja) for clase, caja in motor.localizar(lector, imagen, uso) if clase in clases]
    if not elegidos:
        return []
    cajas = [caja for _clase, caja in elegidos]
    ajustadas = aislado("motor.graficos:ajustar", datos, "documento_no_valido", pagina=n, cajas=cajas)
    salida = []
    for (clase, _caja), a in zip(elegidos, ajustadas, strict=True):
        if a is None or (clase == LOGO and motor.parecida(a["huella"], permitidos)):
            continue
        salida.append({"clase": clase, "pagina": n, "caja": a["caja"]})
    return salida


def permitidas() -> list[str]:
    """Las huellas de los logos permitidos."""
    from parametros.models import LogoPermitido

    return list(LogoPermitido.objects.values_list("huella", flat=True))


def zonas(graficos: list[dict]) -> list[list]:
    """Como las zonas dibujadas al revisar: `[página, x0, y0, x1, y1]`."""
    return [[g["pagina"], *g["caja"]] for g in graficos]
