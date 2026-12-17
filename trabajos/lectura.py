"""Lectura de las páginas escaneadas: Tesseract siempre y, si está configurado, el modelo con visión.

El modelo complementa a Tesseract, nunca lo sustituye. Si no está disponible o falla, el documento se
lee solo con Tesseract y se avisa.
"""

import logging

from django.conf import settings

from motor.aislado import Limite, ejecutar
from motor.extraccion import Extraido
from motor.llm import ErrorLLM, Modelo, Uso, parametros
from motor.ocr import SinOCR, Tesseract, a_pagina
from motor.vision import Leida, combinar, transcribir

from . import modelo
from .errores import ErrorProceso

log = logging.getLogger(__name__)
LADO = 2000  # lado máximo de la imagen que se envía al modelo


def _vision(lectura: dict, m: Modelo, uso: Uso) -> tuple[list[tuple[str, tuple, int]], bool]:
    """Palabras del modelo situadas en la página, y si alguna línea no se ha podido situar.

    Una línea que no se sitúa ocupa la zona entera: si contiene un dato, se tacha toda la zona.
    """
    palabras, sin_situar, linea = [], False, 0
    for zona in lectura["zonas"]:
        lineas = transcribir(m, zona["imagen"], uso)
        c = combinar([Leida(w[0], tuple(w[1:5])) for w in zona["palabras"]], lineas)
        centro_anterior = None
        for texto, caja in c.palabras:
            centro = (caja[1] + caja[3]) / 2
            if centro_anterior is None or abs(centro - centro_anterior) > (caja[3] - caja[1]) / 2:
                linea += 1
            centro_anterior = centro
            palabras.append((texto, a_pagina(zona, caja), linea))
        for texto in c.sin_situar:
            linea += 1
            palabras.append((texto, tuple(zona["clip"]), linea))
        sin_situar = sin_situar or bool(c.sin_situar)
    return palabras, sin_situar


def leer_escaneadas(datos: bytes, extraido: Extraido, configuracion: dict) -> tuple[list[str], Uso]:
    """Añade a `extraido` lo leído en las zonas sin texto utilizable. Devuelve los avisos y el uso del modelo."""
    paginas = extraido.necesita_ocr()
    avisos, uso = set(), Uso()
    if not paginas:
        return [], uso
    try:
        Tesseract()
    except SinOCR:
        raise ErrorProceso("ocr_no_disponible") from None
    lectura, proceso, p = configuracion["lectura"], configuracion["proceso"], configuracion["modelo"]
    modo = lectura["vision"]
    con_vision = modo != "desactivado" and bool(p["vision"]) and bool(settings.LITELLM_BASE_URL)
    if modo != "desactivado" and not con_vision:
        avisos.add("vision_no_disponible")
    cliente = modelo.cliente(p["espera"]) if con_vision else None
    lector = (
        Modelo(
            cliente, p["vision"], intentos=p["intentos"], parametros=parametros(p.get("adicionales_vision"))
        )
        if cliente
        else None
    )
    try:
        for n in paginas:
            try:
                r = ejecutar(
                    "motor.ocr:reconocer",
                    datos,
                    memoria_mb=proceso["memoria"],
                    segundos=proceso["tiempo"],
                    pagina=n,
                    zonas=extraido.paginas[n]["ocr"],
                    idiomas=lectura["idiomas"],
                    resolucion=lectura["resolucion"],
                    imagen=LADO if con_vision else 0,
                )
            except Limite:
                raise ErrorProceso("ocr_fallo") from None
            extraido.anadir_ocr(r)
            dudosa = r["confianza"] is not None and r["confianza"] < lectura["confianza"]
            if con_vision and (modo == "siempre" or dudosa):
                try:
                    palabras, sin_situar = _vision(r, lector, uso)
                except ErrorLLM as e:
                    log.warning("falla el modelo con visión: %s", e)  # sin el detalle: puede citar la página
                    avisos.add("vision_fallo")
                    con_vision = False  # el resto de páginas, solo con Tesseract
                else:
                    extraido.anadir(n, palabras)
                    if sin_situar:
                        avisos.add("vision_sin_situar")
                    continue
            if dudosa:
                avisos.add("ocr_baja_confianza")
    finally:
        if cliente:
            cliente.close()
    if uso.llamadas:
        log.info(
            "visión: %s llamadas, %s reintentos, %s tokens de entrada y %s de salida, %.1f s",
            uso.llamadas, uso.reintentos, uso.tokens_entrada, uso.tokens_salida, sum(uso.latencias),
        )  # fmt: skip
    return sorted(avisos), uso
