"""Comparación de una lectura con el contenido real de la página."""

from collections import Counter
from dataclasses import dataclass

import numpy as np
import pymupdf
from PIL import Image, ImageDraw

from evaluacion.limpieza.buscar import Unidad, buscar, buscar_aproximado, buscar_en_columnas, normalizar

CUBIERTO = 0.97  # proporción de tinta del dato que debe quedar tapada
MARGEN = 2 / 72  # pulgadas que se añaden alrededor de cada palabra al taparla


@dataclass
class Dato:
    valor: str
    infotipo: str
    tinta: np.ndarray  # puntos (x, y) con tinta del dato, en píxeles del escaneado


def _afin(origen, destino) -> np.ndarray:
    """Matriz 2x3 que lleva un cuadrilátero a otro."""
    a = np.array([[*p, 1] for p in origen], float)
    return np.linalg.lstsq(a, np.array(destino, float), rcond=None)[0].T


def datos_de_pagina(
    limpio: pymupdf.Page, anotaciones: list[dict], escaneadas: list[dict], escala: float
) -> list[Dato]:
    """Datos de la página con la posición exacta de su tinta.

    La tinta se toma del PDF original, sin ruido ni sellos, y se traslada a la imagen escaneada.
    """
    pix = limpio.get_pixmap(dpi=144, colorspace="gray")
    px = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
    datos = []
    for a, e in zip(anotaciones, escaneadas, strict=True):
        if a["clase"] != "positivo":
            continue
        puntos = []
        for za, ze in zip(a["zonas"], e["zonas"], strict=True):
            if za["pagina"] != limpio.number:
                continue
            (x0, y0), _, (x1, y1), _ = za["cuad"]
            ys, xs = np.nonzero(px[int(y0 * 2) : int(y1 * 2) + 1, int(x0 * 2) : int(x1 * 2) + 1] < 110)
            p = np.stack([(xs + int(x0 * 2) + 0.5) / 2, (ys + int(y0 * 2) + 0.5) / 2, np.ones(len(xs))])
            puntos.append((_afin(za["cuad"], ze["cuad"]) @ p).T * escala)
        # Los datos partidos entre páginas se evalúan por separado: aquí solo se ve una parte.
        if puntos and len({z["pagina"] for z in a["zonas"]}) == 1:
            datos.append(Dato(a["valor"], a["infotipo"], np.concatenate(puntos)))
    return datos


def mascara(tamano: tuple[int, int], cuads: list[tuple], margen: float) -> np.ndarray:
    img = Image.new("1", tamano)
    d = ImageDraw.Draw(img)
    for c in cuads:
        c = np.array(c, float)
        u = (c[1] - c[0]) / (np.linalg.norm(c[1] - c[0]) or 1) * margen
        v = (c[3] - c[0]) / (np.linalg.norm(c[3] - c[0]) or 1) * margen
        d.polygon([tuple(p) for p in (c[0] - u - v, c[1] + u - v, c[2] + u + v, c[3] - u + v)], fill=1)
    return np.array(img)


def cubierta(m: np.ndarray, tinta: np.ndarray) -> float:
    if not len(tinta):
        return 1.0
    x, y = tinta.astype(int).T
    dentro = (x >= 0) & (y >= 0) & (x < m.shape[1]) & (y < m.shape[0])
    return float(m[y[dentro], x[dentro]].sum() / len(tinta))


@dataclass
class Medida:
    datos: int = 0
    situados: int = 0  # alguna palabra leída cubre la tinta del dato, aunque esté mal leída
    leidos: int = 0  # el valor exacto aparece en la lectura
    borrables: int = 0  # el valor exacto aparece y tapar esas palabras lo oculta por completo
    aproximados: int = 0  # como «borrables», admitiendo unas pocas letras distintas
    palabras: int = 0  # del documento original
    acertadas: int = 0
    sobrantes: int = 0

    def __add__(self, o: "Medida") -> "Medida":
        return Medida(*(a + b for a, b in zip(vars(self).values(), vars(o).values(), strict=True)))


def medir(
    lecturas: list[list[Unidad]], datos: list[Dato], texto: str, tamano, ppp: float
) -> tuple[Medida, list[str]]:
    """Mide una o varias lecturas complementarias de la misma página. Devuelve también los datos no borrables."""
    m, fallos = Medida(datos=len(datos)), []
    margen = MARGEN * ppp
    todo = mascara(tamano, [u.cuad for lectura in lecturas for u in lectura], margen)
    for d in datos:
        hallazgos = [h for lec in lecturas for h in buscar(lec, d.valor) + buscar_en_columnas(lec, d.valor)]
        m.situados += cubierta(todo, d.tinta) >= CUBIERTO
        m.leidos += bool(hallazgos)
        zona = mascara(tamano, [u.cuad for h in hallazgos for u in h], margen)
        if hallazgos and cubierta(zona, d.tinta) >= CUBIERTO:
            m.borrables += 1
            m.aproximados += 1
            continue
        fallos.append(d.valor)
        hallazgos += [h for lec in lecturas for h in buscar_aproximado(lec, d.valor)]
        zona = mascara(tamano, [u.cuad for h in hallazgos for u in h], margen)
        m.aproximados += bool(hallazgos) and cubierta(zona, d.tinta) >= CUBIERTO
    reales = Counter(p for p in map(normalizar, texto.split()) if p)
    vistas = Counter()
    for lectura in lecturas:  # una palabra cuenta si la acierta cualquiera de las lecturas
        vistas |= Counter(p for u in lectura for p in map(normalizar, u.texto.split()) if p)
    m.palabras = reales.total()
    m.acertadas = (reales & vistas).total()
    m.sobrantes = (vistas - reales).total()
    return m, fallos
