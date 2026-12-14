"""Sitúa en la página el texto de un modelo con visión usando las posiciones de Tesseract.

El texto del modelo nunca sustituye al de Tesseract: son dos lecturas de la misma página y los datos se buscan
en ambas. Así, una omisión del modelo no elimina lo que Tesseract sí había leído.
"""

import math
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from evaluacion.limpieza.buscar import normalizar

from .pagina import Palabra
from .vision import Linea

PARECIDO_LINEA = 0.5
PARECIDO_PALABRA = 0.5


@dataclass
class Combinada:
    palabras: list[Palabra] = field(default_factory=list)  # texto del modelo con posición de Tesseract
    aproximadas: int = 0  # palabras situadas en un hueco entre otras dos, o en su línea completa
    sin_situar: list[str] = field(default_factory=list)  # líneas del modelo que no están en la página


def en_lineas(palabras: list[Palabra]) -> list[list[Palabra]]:
    """Agrupa por altura, sin hacer caso de los bloques: une las celdas de una fila. Requiere página recta."""
    lineas: list[list[Palabra]] = []
    for p in sorted(palabras, key=lambda p: p.cuad[0][1] + p.cuad[3][1]):
        centro, alto = (p.cuad[0][1] + p.cuad[3][1]) / 2, p.cuad[3][1] - p.cuad[0][1]
        for linea in reversed(lineas[-4:]):
            centros = [(q.cuad[0][1] + q.cuad[3][1]) / 2 for q in linea]
            altos = [q.cuad[3][1] - q.cuad[0][1] for q in linea]
            if abs(sum(centros) / len(centros) - centro) < 0.45 * max(alto, sum(altos) / len(altos)):
                linea.append(p)
                break
        else:
            lineas.append([p])
    return [sorted(linea, key=lambda p: p.cuad[0][0]) for linea in lineas]


def parecido(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def _alinear(a: list, b: list, puntos, minimo: float) -> list[tuple[int | None, int | None]]:
    """Alineación que conserva el orden y maximiza el parecido total. Devuelve parejas de índices."""
    n, m = len(a), len(b)
    s = [[puntos(x, y) for y in b] for x in a]
    t = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            junto = s[i][j] + t[i + 1][j + 1] if s[i][j] >= minimo else -1
            t[i][j] = max(junto, t[i + 1][j], t[i][j + 1])
    parejas, i, j = [], 0, 0
    while i < n or j < m:
        if i < n and j < m and s[i][j] >= minimo and math.isclose(t[i][j], s[i][j] + t[i + 1][j + 1]):
            parejas.append((i, j))
            i, j = i + 1, j + 1
        elif j < m and (i == n or math.isclose(t[i][j], t[i][j + 1])):
            parejas.append((None, j))
            j += 1
        else:
            parejas.append((i, None))
            i += 1
    return parejas


def _caja(palabras: list[Palabra]) -> tuple[float, float, float, float]:
    xs = [x for p in palabras for x, _ in p.cuad]
    ys = [y for p in palabras for _, y in p.cuad]
    return min(xs), min(ys), max(xs), max(ys)


def _rect(x0, y0, x1, y1) -> tuple:
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def _situar_palabras(leidas: list[Palabra], textos: list[str], linea: int, c: Combinada) -> list[Palabra]:
    """Asigna a cada palabra del modelo la caja de su equivalente o, si no lo tiene, la del hueco que ocupa."""
    parejas = _alinear(
        leidas,
        textos,
        lambda p, t: parecido(normalizar(p.texto) or p.texto, normalizar(t) or t),
        PARECIDO_PALABRA,
    )
    x0, y0, x1, y1 = _caja(leidas)
    salida: list[Palabra] = []
    k = 0
    while k < len(parejas):
        i, j = parejas[k]
        if i is not None and j is not None:
            salida.append(Palabra(textos[j], leidas[i].cuad, linea, confianza=100))
            k += 1
            continue
        # Tramo sin correspondencia: las palabras del modelo ocupan todo el espacio entre las dos vecinas.
        tramo = []
        anterior = k and leidas[parejas[k - 1][0]].cuad[1][0]
        while k < len(parejas) and None in parejas[k]:
            tramo.append(parejas[k])
            k += 1
        propias = [leidas[a] for a, _ in tramo if a is not None]
        nuevas = [textos[b] for _, b in tramo if b is not None]
        izquierda = anterior if anterior else x0
        derecha = leidas[parejas[k][0]].cuad[0][0] if k < len(parejas) else x1
        if propias:
            a, _, b, _ = _caja(propias)
            izquierda, derecha = min(izquierda, a), max(derecha, b)
        if nuevas and derecha - izquierda < 0.8 * (y1 - y0):
            izquierda, derecha = x0, x1  # no cabe nada en el hueco: solo es fiable la línea completa
        # Una sola unidad: no se sabe qué parte del hueco corresponde a cada palabra.
        if nuevas:
            c.aproximadas += len(nuevas)
            salida.append(Palabra(" ".join(nuevas), _rect(izquierda, y0, derecha, y1), linea, confianza=0))
    return salida


def combinar(palabras: list[Palabra], lineas: list[Linea]) -> Combinada:
    """Une las líneas del modelo con las de Tesseract. Las cajas del modelo no se usan."""
    c = Combinada()
    leidas = en_lineas(palabras)
    # Un modelo puede devolver cada celda como una línea: se admiten varias por cada línea leída.
    textos = [normalizar("".join(p.texto for p in linea)) for linea in leidas]
    usadas: set[int] = set()
    for j_texto, n in _alinear_lineas(textos, lineas):
        linea = lineas[j_texto]
        if n is None:
            c.sin_situar.append(linea.texto)
            continue
        usadas.add(n)
        c.palabras += _situar_palabras(leidas[n], linea.texto.replace("|", " ").split(), n, c)
    return c


def _contenida(corta: str, larga: str) -> float:
    """Parecido de un texto con la parte de la línea a la que más se asemeja."""
    if not corta or not larga:
        return 0.0
    bloques = SequenceMatcher(None, corta, larga, autojunk=False).get_matching_blocks()
    return sum(b.size for b in bloques if b.size > 1 or len(corta) < 4) / len(corta)


def _alinear_lineas(textos: list[str], lineas: list[Linea]) -> list[tuple[int, int | None]]:
    """Línea leída que corresponde a cada línea del modelo, avanzando en el orden de la página."""
    normales = [normalizar(x.texto) for x in lineas]
    parejas = _alinear(normales, textos, parecido, PARECIDO_LINEA)
    destino: dict[int, int | None] = {i: j for i, j in parejas if i is not None}
    for i, t in enumerate(normales):
        if destino.get(i) is not None or not t:
            continue
        # Sin pareja: puede ser una celda de una fila ya asignada o estar en otro orden.
        puntos = [(max(_contenida(t, x), parecido(t, x)), -abs(i - j), j) for j, x in enumerate(textos)]
        if puntos and (mejor := max(puntos))[0] >= 0.7:
            destino[i] = mejor[2]
    return [(i, destino.get(i)) for i in range(len(lineas)) if normales[i]]
