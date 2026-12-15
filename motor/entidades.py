"""Forma canónica de cada dato, para reconocer que dos textos distintos se refieren a lo mismo."""

import re

from .controles import MESES
from .localizar import simplificar

_TRATAMIENTO = re.compile(
    r"^\s*(?:(?:D\.\s?ª|D\.|Dña\.?|Don|Doña|Sr(?:a|es|as)?\.?|Dra?\.?|Ilm[oa]\.?|Excm[oa]\.?|señor(?:a|es|as)?)\s+)+",
    re.IGNORECASE,
)
_ENLACES = {"de", "del", "la", "las", "los", "y", "i", "e", "da", "do", "dos"}
_SOCIEDAD = re.compile(
    r"[,\s]+(?:S\.?\s?L\.?(?:\s?[UPL]\.?)?|S\.?\s?A\.?(?:\s?U\.?)?|S\.?\s?Coop\.?|C\.?\s?B\.?)\s*$",
    re.IGNORECASE,
)
_MESES = {simplificar(m)[0][:4]: n for n, m in enumerate(MESES, 1)} | {
    "gene": 1, "xane": 1, "març": 3, "marc": 3, "maig": 5, "maio": 5, "juny": 6, "xuno": 6, "juli": 7, "xull": 7,
    "agos": 8, "sete": 9, "outu": 10, "dese": 12, "dece": 12, "febr": 2,
}  # fmt: skip


def sin_tratamiento(nombre: str) -> str:
    return _TRATAMIENTO.sub("", nombre)


def palabras_de_nombre(nombre: str) -> tuple[str, ...]:
    """«D.ª Núria de la Peña» y «PEÑA, NÚRIA» tienen las mismas palabras."""
    partes = re.findall(r"[^\W\d_]+", sin_tratamiento(nombre))
    return tuple(sorted(p for p in (simplificar(x)[0] for x in partes) if p not in _ENLACES))


def _fecha(valor: str) -> str:
    n = re.findall(r"\d+", valor)
    if mes := next(
        (m for p in re.findall(r"[^\W\d_]{4,}", valor) if (m := _MESES.get(simplificar(p)[0][:4]))), 0
    ):
        dia, anio = (n[0], n[-1]) if len(n) >= 2 else ("1", n[-1] if n else "0")
        return f"{int(anio):04d}-{mes:02d}-{int(dia):02d}"
    if len(n) >= 3 and len(n[0]) == 4:
        return "-".join([n[0], n[1].zfill(2), n[2].zfill(2), *n[3:]])
    if len(n) == 3:
        anio = n[2] if len(n[2]) == 4 else ("19" if int(n[2]) > 40 else "20") + n[2]
        return f"{anio}-{n[1].zfill(2)}-{n[0].zfill(2)}"
    return simplificar(valor)[0]


def canonica(infotipo: str, valor: str) -> str:
    simple = simplificar(valor)[0]
    if infotipo == "PERSONA":
        return " ".join(palabras_de_nombre(valor)) or simple
    if infotipo == "TELEFONO":
        return simple[-9:]
    if infotipo in ("FECHA", "FECHA_NACIMIENTO"):
        return _fecha(valor)
    if infotipo == "ORGANIZACION":
        return simplificar(_SOCIEDAD.sub("", valor))[0] or simple
    if infotipo == "URL":
        return re.sub(r"^(?:https?://)?(?:www\.)?|/+$", "", valor.casefold())
    if infotipo == "DNI":
        return simple.zfill(9)
    return simple


def agrupar(datos: list[tuple[str, str]]) -> list[str]:
    """Identificador de la entidad a la que se refiere cada (infotipo, valor).

    Un nombre incompleto se asigna a la única persona que lo contiene. Si hay varias posibles, queda aparte:
    unirlo a la equivocada atribuiría a alguien los datos de otro.
    """
    claves = [(i, canonica(i, v)) for i, v in datos]
    nombres = {c: frozenset(c.split()) for i, c in claves if i == "PERSONA"}
    destino = {}
    for c, palabras in nombres.items():
        mayores = [o for o, otras in nombres.items() if palabras < otras]
        # Los más completos: «Ana Ruiz» puede estar en «Ana Ruiz Gil» y esta en «Ana Ruiz Gil Mora».
        finales = [m for m in mayores if not any(nombres[m] < nombres[o] for o in mayores)]
        destino[c] = finales[0] if len(finales) == 1 else c
    # La fecha de nacimiento y la misma fecha citada sin contexto son el mismo dato.
    return [
        f"PERSONA:{destino[c]}" if i == "PERSONA" else f"{'FECHA' if i == 'FECHA_NACIMIENTO' else i}:{c}"
        for i, c in claves
    ]
