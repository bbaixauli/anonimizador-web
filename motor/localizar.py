"""Búsqueda en el texto de los datos que devuelve un modelo, que no siempre los copia literalmente."""

import re
import unicodedata

import numpy as np


def _patron(valor: str) -> str | None:
    partes = [re.escape(p) for p in valor.split()]
    if not partes:
        return None
    patron = r"\s+".join(partes)
    if re.match(r"\w", valor.strip()):
        patron = r"(?<!\w)" + patron
    if re.search(r"\w$", valor.strip()):
        patron += r"(?!\w)"
    return patron


def simplificar(texto: str) -> tuple[str, list[int]]:
    """Letras y cifras sin tildes ni mayúsculas, y la posición original de cada una."""
    salida, posiciones = [], []
    for i, c in enumerate(texto):
        for s in unicodedata.normalize("NFKD", c).casefold():
            if s.isalnum():
                salida.append(s)
                posiciones.append(i)
    return "".join(salida), posiciones


class Localizador:
    """Guarda el texto simplificado, que solo se calcula si hace falta."""

    def __init__(self, texto: str):
        self.texto = texto
        self._simple: tuple[str, list[int]] | None = None

    def buscar(self, valor: str) -> list[tuple[int, int]]:
        """Todas las apariciones, de la forma más estricta a la más tolerante: literal, sin distinguir
        mayúsculas, sin tildes ni signos y, por último, con alguna errata."""
        patron = _patron(valor)
        if patron is None:
            return []
        for banderas in (0, re.IGNORECASE):
            if tramos := [m.span() for m in re.finditer(patron, self.texto, banderas)]:
                return tramos
        simple, posiciones = self.simple
        objetivo = simplificar(valor)[0]
        if len(objetivo) < 3:
            return []
        tramos = [(m.start(), m.end()) for m in re.finditer(re.escape(objetivo), simple)]
        tramos = [t for t in tramos if self._limites(*t)] or self._aproximado(objetivo)
        return [(posiciones[a], posiciones[b - 1] + 1) for a, b in tramos]

    @property
    def simple(self) -> tuple[str, list[int]]:
        if self._simple is None:
            self._simple = simplificar(self.texto)
        return self._simple

    def todas(self, valor: str, *, minusculas: bool = False) -> list[tuple[int, int]]:
        """Todas las apariciones, sin distinguir mayúsculas, tildes, espacios ni signos.

        Salvo que se admitan `minusculas`, una sola palabra debe empezar por mayúscula: «Rosa» es un nombre y
        «rosa» no.
        """
        simple, posiciones = self.simple
        objetivo = simplificar(valor)[0]
        if len(objetivo) < 3:
            return []
        palabra = valor.strip().isalpha() and not minusculas
        tramos, i = [], -1
        while (i := simple.find(objetivo, i + 1)) >= 0:
            a, b = posiciones[i], posiciones[i + len(objetivo) - 1] + 1
            if not self._limites(i, i + len(objetivo)) or (palabra and self.texto[a].islower()):
                continue
            # Los signos del valor («S.L.») también forman parte de él.
            if cola := re.search(r"[^\w\s]+$", valor):
                b += len(cola[0]) if self.texto.startswith(cola[0], b) else 0
            tramos.append((a, b))
        return tramos

    def _limites(self, a: int, b: int) -> bool:
        """No empieza ni acaba en mitad de una palabra: «Ana» no está en «Anabel»."""
        simple, posiciones = self.simple
        antes = a == 0 or posiciones[a] - posiciones[a - 1] != 1
        return antes and (b == len(simple) or posiciones[b] - posiciones[b - 1] != 1)

    def _aproximado(self, objetivo: str) -> list[tuple[int, int]]:
        """Con una letra distinta, añadida o perdida, o dos a partir de 16. Los valores cortos, no."""
        if len(objetivo) < 6:
            return []
        return aproximado(self.simple[0], objetivo, 1 + (len(objetivo) >= 16))


def aproximado(texto: str, objetivo: str, errores: int) -> list[tuple[int, int]]:
    """Tramos de `texto` que coinciden con el objetivo salvo en un número máximo de letras."""
    if not texto or not objetivo:
        return []
    letras = np.frombuffer(texto.encode("utf-32-le"), np.uint32)

    def distancias(patron: str, codigos: np.ndarray) -> np.ndarray:
        """Errores mínimos de una aparición del patrón que acabe en cada posición."""
        indices = np.arange(len(codigos) + 1)
        fila = np.zeros(len(codigos) + 1, int)
        for i, c in enumerate(patron, 1):
            nueva = np.empty_like(fila)
            nueva[0] = i
            nueva[1:] = np.minimum(fila[:-1] + (codigos != ord(c)), fila[1:] + 1)
            fila = np.minimum.accumulate(nueva - indices) + indices
        return fila

    finales = distancias(objetivo, letras)
    hallados, ultimo = [], -1
    for fin in np.nonzero(finales <= errores)[0]:
        if fin <= ultimo or finales[fin] > finales[fin : fin + errores + 1].min():
            continue  # hay un final mejor un poco más adelante
        desde = max(0, fin - len(objetivo) - errores)
        inversa = distancias(objetivo[::-1], letras[desde:fin][::-1])
        largo = int(np.argmin(inversa[len(objetivo) - errores :])) + len(objetivo) - errores
        hallados.append((max(desde, int(fin) - largo), int(fin)))
        ultimo = fin + len(objetivo) // 2
    return hallados
