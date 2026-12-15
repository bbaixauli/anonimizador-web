"""Lista única de datos que se deben transformar, a partir de lo que encuentra cada detector."""

import re
from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass

from .deteccion import Deteccion, combinar, fusionar
from .entidades import agrupar, palabras_de_nombre, sin_tratamiento
from .localizar import Localizador, simplificar

# En caso de empate, primero los que identifican por sí solos.
_PRIORIDAD = (
    "DNI",
    "NIE",
    "IBAN",
    "CCC",
    "TARJETA",
    "NSS",
    "CIF",
    "PASAPORTE",
    "EMAIL",
    "TELEFONO",
    "PERSONA",
)


@dataclass(frozen=True)
class Excepcion:
    """Término que no se transforma. Por defecto debe coincidir con el dato completo."""

    termino: str
    completa: bool = True
    mayusculas: bool = False  # si es cierto, se distinguen
    tildes: bool = False
    infotipos: frozenset[str] | None = None

    def _normalizar(self, texto: str) -> str:
        if not self.tildes:
            # Se quitan letra a letra para conservar los signos, que separan palabras.
            texto = "".join(
                simplificar(c)[0] if c.isalnum() and c.islower() else _sin_tilde(c) for c in texto
            )
        if not self.mayusculas:
            texto = texto.casefold()
        return " ".join(re.findall(r"\w+", texto))

    def afecta(self, infotipo: str, valor: str) -> bool:
        if self.infotipos is not None and infotipo not in self.infotipos:
            return False
        termino = self._normalizar(self.termino)
        if not termino:
            return False
        formas = {self._normalizar(valor)}
        if infotipo == "PERSONA":
            formas.add(self._normalizar(sin_tratamiento(valor)))
        return termino in formas or (not self.completa and any(f" {termino} " in f" {f} " for f in formas))


def _sin_tilde(c: str) -> str:
    simple = simplificar(c)[0]
    return simple.upper() if c.isupper() and simple else c


@dataclass(frozen=True)
class Hallazgo:
    inicio: int
    fin: int
    infotipo: str
    entidad: str  # la misma para todas las formas de un mismo dato
    confianza: float = 1.0
    origen: str = ""

    def como_dict(self) -> dict:
        return asdict(self)


def propagar(texto: str, detecciones: list[Deteccion]) -> list[Deteccion]:
    """Busca en todo el texto los datos ya encontrados: el contexto puede delatarlos en un solo sitio."""
    localizador, valores = Localizador(texto), {}
    for d in detecciones:
        valor = texto[d.inicio : d.fin]
        # Un número corto («2024») puede ser un dato en un sitio y el año en todos los demás.
        if not re.fullmatch(r"\W*(?:\d\W*){1,4}", valor):
            valores.setdefault((d.infotipo, valor), d)
        if d.infotipo == "PERSONA":
            # «Ana Ruiz Gil» también puede aparecer como «Ana Ruiz» o «Ruiz Gil», pero no se busca «Ruiz» solo:
            # muchos apellidos son palabras corrientes.
            nombre = re.findall(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", sin_tratamiento(valor))
            for i in range(len(nombre)):
                for j in range(i + 2, len(nombre) + 1):
                    parte = nombre[i:j]
                    if len(palabras_de_nombre(" ".join(parte))) >= 2:
                        valores.setdefault((d.infotipo, " ".join(parte)), d)
    nuevas = [
        Deteccion(a, b, infotipo, d.confianza, "propagación")
        for (infotipo, valor), d in valores.items()
        for a, b in localizador.todas(valor)
    ]
    return fusionar([*detecciones, *nuevas])


def resolver(texto: str, detecciones: Iterable[Deteccion]) -> list[Deteccion]:
    """Elimina los solapamientos sin dejar visible ningún texto que estuviera cubierto.

    Prevalece la detección más larga y, después, la de mayor confianza y prioridad. De las demás se conserva la
    parte que sobresale.
    """

    def orden(d: Deteccion):
        prioridad = _PRIORIDAD.index(d.infotipo) if d.infotipo in _PRIORIDAD else len(_PRIORIDAD)
        return -(d.fin - d.inicio), -d.confianza, prioridad, d.inicio

    ocupado = bytearray(len(texto))
    elegidas = []
    for d in sorted(detecciones, key=orden):
        i = d.inicio
        while i < d.fin:
            if ocupado[i]:
                i += 1
                continue
            j = i
            while j < d.fin and not ocupado[j]:
                j += 1
            if (i, j) == (d.inicio, d.fin):
                elegidas.append(d)
            elif any(c.isalnum() for c in texto[i:j]):
                # La parte que sobresale, sin los espacios y signos que la separaban.
                a = next(k for k in range(i, j) if texto[k].isalnum())
                b = next(k for k in range(j - 1, i - 1, -1) if texto[k].isalnum()) + 1
                elegidas.append(Deteccion(a, b, d.infotipo, d.confianza, d.origen))
            ocupado[i:j] = b"\x01" * (j - i)
            i = j
    return sorted(elegidas)


def analizar(
    texto: str,
    reglas: list[Deteccion],
    modelo: list[Deteccion] = (),
    *,
    excepciones: Collection[Excepcion] = (),
) -> list[Hallazgo]:
    """Combina los detectores, propaga, aplica las excepciones y agrupa los datos por entidad."""

    def exceptuada(d: Deteccion) -> bool:
        return any(e.afecta(d.infotipo, texto[d.inicio : d.fin]) for e in excepciones)

    # Las excepciones se aplican a cada dato por separado, antes de resolver los solapamientos: exceptuar
    # «Valencia» no afecta a «Calle Valencia, 12».
    detecciones = [d for d in combinar(reglas, list(modelo)) if not exceptuada(d)]
    detecciones = [d for d in propagar(texto, detecciones) if not exceptuada(d)]
    finales = resolver(texto, detecciones)
    entidades = agrupar([(d.infotipo, texto[d.inicio : d.fin]) for d in finales])
    return [
        Hallazgo(d.inicio, d.fin, d.infotipo, e, d.confianza, d.origen)
        for d, e in zip(finales, entidades, strict=True)
    ]
