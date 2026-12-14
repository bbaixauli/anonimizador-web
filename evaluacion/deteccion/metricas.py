"""Comparación de las detecciones con las anotaciones del corpus.

- Exhaustividad: datos cuyo texto queda cubierto por completo, sea cual sea el infotipo asignado.
  Es la medida principal: un dato no cubierto es una fuga.
- Tipo correcto: de los datos cubiertos, los que tienen asignado su infotipo.
- Precisión: detecciones que corresponden a un dato de su infotipo y no abarcan sobre todo texto ajeno.
"""

from collections import Counter
from dataclasses import dataclass, field

from motor.deteccion import Deteccion


@dataclass
class Recuento:
    total: int = 0
    cubiertos: int = 0
    tipo_correcto: int = 0
    detecciones: int = 0
    aciertos: int = 0

    @property
    def exhaustividad(self) -> float | None:
        return self.cubiertos / self.total if self.total else None

    @property
    def tipo(self) -> float | None:
        return self.tipo_correcto / self.cubiertos if self.cubiertos else None

    @property
    def precision(self) -> float | None:
        return self.aciertos / self.detecciones if self.detecciones else None


@dataclass
class Resultado:
    por_infotipo: dict[str, Recuento] = field(default_factory=dict)
    negativos: int = 0
    negativos_marcados: int = 0
    fugas: Counter = field(default_factory=Counter)
    sobrantes: Counter = field(default_factory=Counter)

    @property
    def total(self) -> Recuento:
        r = Recuento()
        for otro in self.por_infotipo.values():
            for campo in vars(r):
                setattr(r, campo, getattr(r, campo) + getattr(otro, campo))
        return r

    def _de(self, infotipo: str) -> Recuento:
        return self.por_infotipo.setdefault(infotipo, Recuento())

    def anadir(self, texto: str, anotaciones: list[dict], detecciones: list[Deteccion]) -> None:
        def letras(inicio: int, fin: int) -> set[int]:
            return {i for i in range(inicio, fin) if texto[i].isalnum()}

        detectado = [(d, letras(d.inicio, d.fin)) for d in detecciones]
        cubierto = set().union(*(s for _, s in detectado))
        tramos = {"positivo": [], "negativo": [], "opcional": []}
        for a in anotaciones:
            tramos[a["clase"]].append((a, letras(a["inicio"], a["fin"])))

        for a, s in tramos["positivo"]:
            r = self._de(a["infotipo"])
            r.total += 1
            if s <= cubierto:
                r.cubiertos += 1
                r.tipo_correcto += any(d.infotipo == a["infotipo"] and s & ds for d, ds in detectado)
            else:
                self.fugas[f"{a['infotipo']}: {a['valor']}"] += 1
        for _, s in tramos["negativo"]:
            self.negativos += 1
            self.negativos_marcados += bool(s & cubierto)

        positivo = set().union(*(s for _, s in tramos["positivo"]))
        opcional = set().union(*(s for _, s in tramos["opcional"]))
        for d, s in detectado:
            if s & opcional and not s & positivo:
                continue  # caso dudoso: no puntúa
            r = self._de(d.infotipo)
            r.detecciones += 1
            mismo_tipo = any(a["infotipo"] == d.infotipo and s & ps for a, ps in tramos["positivo"])
            if mismo_tipo and len(s & (positivo | opcional)) * 2 >= len(s):
                r.aciertos += 1
            else:
                self.sobrantes[f"{d.infotipo}: {texto[d.inicio : d.fin]}"] += 1
