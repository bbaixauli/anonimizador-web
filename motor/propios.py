"""Infotipos definidos por quien usa la aplicación: formatos, expresiones regulares o listas de términos."""

import math
import re
import unicodedata
from dataclasses import dataclass

import regex

from .deteccion import Deteccion, fusionar
from .localizar import Localizador
from .reglas import EQUIVALENTES, VENTANA

MAXIMO_PATRON = 500
_COMODINES = {"#": r"\d", "@": r"[^\W\d_]", "?": r"[^\W_]"}


class ErrorPatron(Exception):
    """La expresión no es válida."""


class PatronCostoso(Exception):
    """La expresión tarda demasiado. Algunas, aplicadas a ciertos textos, no acabarían nunca."""


def formato_a_patron(formato: str) -> str:
    """«EXP/####» es EXP/ seguido de cuatro cifras. `@` es una letra y `?` una letra o una cifra."""
    partes = []
    for m in re.finditer(r"([#@?])\1*|\s+|[^#@?\s]+", formato.strip()):
        if m[1]:
            partes.append(f"{_COMODINES[m[1]]}{{{len(m[0])}}}")
        else:
            partes.append(r"\s" if m[0].isspace() else regex.escape(m[0]))
    return "".join(partes)


def _plano(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.casefold()) if not unicodedata.combining(c))


@dataclass(frozen=True)
class Propio:
    codigo: str
    patrones: tuple[str, ...] = ()
    terminos: tuple[str, ...] = ()
    contexto: tuple[str, ...] = ()  # si hay alguna, debe aparecer poco antes del dato

    def compilar(self) -> list[regex.Pattern]:
        compilados = []
        for p in self.patrones:
            if len(p) > MAXIMO_PATRON:
                raise ErrorPatron("demasiado largo")
            # Las repeticiones anidadas se multiplican al preparar la expresión, antes de que haya tiempo límite.
            if (
                math.prod(max(int(x or 0) for x in n) or 1 for n in re.findall(r"\{(\d*),?(\d*)\}", p))
                > 10_000
            ):
                raise ErrorPatron("repeticiones demasiado grandes")
            try:
                compilados.append(regex.compile(rf"(?<!\w)(?:{p})(?!\w)", regex.IGNORECASE))
            except (regex.error, RecursionError, OverflowError, MemoryError) as e:
                raise ErrorPatron(getattr(e, "msg", "") or "no válida") from None
        return compilados

    def detectar(self, texto: str, espera: float = 10) -> list[Deteccion]:
        """`espera` es el tiempo máximo de cada expresión, en segundos."""
        tramos = []
        simple = texto.translate(EQUIVALENTES)
        for p in self.compilar():
            try:
                tramos += [m.span() for m in p.finditer(simple, timeout=espera) if m.end() > m.start()]
            except TimeoutError:
                raise PatronCostoso from None
        if self.terminos:
            localizador = Localizador(texto)
            for t in self.terminos:
                tramos += localizador.todas(t, minusculas=True)
        if self.contexto:
            palabras = re.compile("|".join(rf"(?<!\w){re.escape(_plano(c))}(?!\w)" for c in self.contexto))
            tramos = [t for t in tramos if palabras.search(_plano(texto[max(0, t[0] - VENTANA) : t[0]]))]
        # Confianza máxima: si coincide con un infotipo predefinido, prevalece el que ha definido la persona.
        return fusionar([Deteccion(a, b, self.codigo, 1.0, "propios") for a, b in tramos])
