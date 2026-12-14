"""Tipo común de los detectores y combinación de sus resultados."""

from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Deteccion:
    inicio: int
    fin: int
    infotipo: str
    confianza: float = 1.0
    origen: str = ""


def fusionar(detecciones: list[Deteccion]) -> list[Deteccion]:
    """Une las detecciones del mismo infotipo que se solapan, sin perder nunca texto cubierto."""
    salida: list[Deteccion] = []
    ultimas: dict[str, int] = {}
    for d in sorted(detecciones):
        i = ultimas.get(d.infotipo)
        if i is not None and d.inicio < salida[i].fin:
            a = salida[i]
            origen = "+".join(sorted({*a.origen.split("+"), *d.origen.split("+")}))
            salida[i] = Deteccion(
                a.inicio, max(a.fin, d.fin), d.infotipo, max(a.confianza, d.confianza), origen
            )
        else:
            ultimas[d.infotipo] = len(salida)
            salida.append(d)
    return salida


def combinar(reglas: list[Deteccion], llm: list[Deteccion]) -> list[Deteccion]:
    """Une ambos detectores. Solo se descarta una detección del LLM si una regla ya cubre todo su texto."""
    utiles = [
        d
        for d in llm
        if not any(r.inicio <= d.inicio and d.fin <= r.fin and r.infotipo != d.infotipo for r in reglas)
    ]
    return fusionar([*reglas, *utiles])
