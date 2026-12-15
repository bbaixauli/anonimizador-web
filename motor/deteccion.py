"""Tipo común de los detectores y combinación de sus resultados."""

from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Deteccion:
    inicio: int
    fin: int
    infotipo: str
    confianza: float = 1.0
    origen: str = ""


class Cobertura:
    """Encuentra las detecciones que contienen a otra sin compararlas todas entre sí."""

    TRAMO = 64

    def __init__(self, detecciones: list[Deteccion]):
        self.tramos: dict[int, list[Deteccion]] = {}
        for d in detecciones:
            for t in range(d.inicio // self.TRAMO, d.fin // self.TRAMO + 1):
                self.tramos.setdefault(t, []).append(d)

    def contienen(self, d: Deteccion) -> list[Deteccion]:
        candidatas = self.tramos.get(d.inicio // self.TRAMO, ())
        return [o for o in candidatas if o.inicio <= d.inicio and d.fin <= o.fin]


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
    cubre = Cobertura(reglas)
    utiles = [d for d in llm if not any(r.infotipo != d.infotipo for r in cubre.contienen(d))]
    return fusionar([*reglas, *utiles])
