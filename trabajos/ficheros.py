"""Ficheros de texto: TXT, Markdown y CSV. Se tratan como un texto, con la misma verificación.

El CSV conserva su estructura: cada celda se trata por separado, pero se analiza todo junto para que el modelo
tenga contexto y el mismo dato reciba el mismo seudónimo en todas las celdas. El resultado se escribe con el
mismo separador y se comprueba que tiene las mismas filas y columnas.
"""

import csv
import io
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from motor.formatos import codificar, decodificar

from . import consumo
from .errores import ErrorProceso
from .models import Contenido, Documento
from .procesadores import Salida
from .proceso import detectar, transformar, verificar_texto
from .revision import pendiente, pide_revision, revisado

# Separadores que no pueden aparecer en un sustituto. Se analizan como tabulador y salto de línea.
CELDA, FILA = "\ue000", "\ue001"  # de uso privado en Unicode


def _hallazgos_por_celda(hallazgos, texto: str):
    """Un dato que cruza el límite de una celda se parte: cada trozo se oculta en su celda."""
    partidos = []
    for h in hallazgos:
        inicio = h.inicio
        for i in range(h.inicio, h.fin):
            if texto[i] in (CELDA, FILA):
                if i > inicio:
                    partidos.append(replace(h, inicio=inicio, fin=i))
                inicio = i + 1
        if h.fin > inicio:
            partidos.append(replace(h, inicio=inicio, fin=h.fin))
    return partidos


def _dialecto(texto: str):
    try:
        return csv.Sniffer().sniff(texto[:20_000], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _filas(texto: str, dialecto) -> list[list[str]]:
    try:
        return list(csv.reader(io.StringIO(texto, newline=""), dialecto, strict=True))
    except csv.Error:
        raise ErrorProceso("documento_no_valido") from None


def procesar_fichero_texto(documento: Documento, avanzar: Callable[[int], None]) -> Salida:
    trabajo = documento.trabajo
    try:
        original, codificacion = decodificar(documento.abrir(Contenido.Tipo.ORIGINAL))
    except ValueError:
        raise ErrorProceso("documento_no_valido") from None
    if CELDA in original or FILA in original:
        raise ErrorProceso("documento_no_valido")
    es_csv = documento.formato == "csv"
    if es_csv:
        dialecto = _dialecto(original)
        filas = _filas(original, dialecto)
        texto = FILA.join(CELDA.join(f) for f in filas)
    else:
        texto = original
    analizable = texto.replace(CELDA, "\t").replace(FILA, "\n")  # misma longitud: mismas posiciones
    if rev := revisado(documento):
        hallazgos, avisos, uso, descartados = rev.hallazgos, rev.avisos, rev.uso, rev.descartados
        if es_csv:  # un dato añadido al revisar también puede cruzar celdas
            hallazgos = _hallazgos_por_celda(hallazgos, texto)
    else:
        hallazgos, avisos, modelo_ = detectar(analizable, trabajo, lambda parte: avanzar(int(90 * parte)))
        uso, descartados = consumo.de_uso(modelo_), []
        if es_csv:
            hallazgos = _hallazgos_por_celda(hallazgos, texto)
        if pide_revision(documento):
            return pendiente(documento, texto=analizable, hallazgos=hallazgos, avisos=avisos, uso=uso)
    r = transformar(texto, hallazgos, trabajo, documento)
    verificar_texto(texto, hallazgos, r, trabajo, descartados)
    if es_csv:
        nuevas = [f.split(CELDA) for f in r.texto.split(FILA)] if r.texto else []
        if [len(f) for f in nuevas] != [len(f) for f in filas]:
            raise ErrorProceso("redaccion_fallo")
        salida = io.StringIO(newline="")
        fin = "\r\n" if "\r\n" in original else "\n"
        csv.writer(salida, dialecto, lineterminator=fin).writerows(nuevas)
        resultado = salida.getvalue()
        if not original.endswith(("\n", "\r")):
            resultado = resultado.removesuffix(fin)
        if [len(f) for f in _filas(resultado, dialecto)] != [len(f) for f in filas]:
            raise ErrorProceso("redaccion_fallo")
    else:
        resultado = r.texto
    datos, _codificacion = codificar(resultado, codificacion)
    return Salida(
        {Contenido.Tipo.RESULTADO: datos},
        dict(Counter(h.infotipo for h in hallazgos)),
        avisos,
        {"caracteres": len(original)} | uso,
    )
