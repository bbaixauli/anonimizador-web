"""Transformación de los datos detectados según el procedimiento y el modo elegidos."""

import random
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .analisis import Hallazgo
from .controles import control_ccc, control_cif, control_luhn, control_nss, letra_dni
from .entidades import canonica, palabras_de_nombre
from .localizar import simplificar


class Procedimiento(StrEnum):
    ANONIMIZAR = "anonimizar"
    PSEUDONIMIZAR = "pseudonimizar"


class Modo(StrEnum):
    ENMASCARAR = "enmascarar"
    TOKENIZAR = "tokenizar"
    SUSTITUIR = "sustituir"


# Una máscara no permite distinguir unos datos de otros, así que no sirve para pseudonimizar.
MODOS = {
    Procedimiento.ANONIMIZAR: (Modo.ENMASCARAR, Modo.TOKENIZAR, Modo.SUSTITUIR),
    Procedimiento.PSEUDONIMIZAR: (Modo.TOKENIZAR, Modo.SUSTITUIR),
}
# De longitud fija: no revelan la del dato.
MASCARAS = {"asteriscos": "*****", "barra": "█████"}

ETIQUETAS = {
    "PERSONA": "PER", "EMAIL": "EMAIL", "TELEFONO": "TEL", "DOMICILIO": "DIR", "CODIGO_POSTAL": "CP", "DNI": "DNI",
    "NIE": "NIE", "CIF": "CIF", "PASAPORTE": "PAS", "NSS": "NSS", "IBAN": "IBAN", "CCC": "CCC", "TARJETA": "TARJ",
    "ORGANIZACION": "ORG", "URL": "URL", "CSV": "CSV", "FECHA_NACIMIENTO": "FNAC", "FECHA": "FECHA", "LUGAR": "LUG",
    "EXPEDIENTE": "EXP", "EMPLEADO": "EMP", "HISTORIA_CLINICA": "NHC", "MATRICULA": "MAT",
}  # fmt: skip


# --- Datos ficticios. Los identificadores tienen el control erróneo o un rango sin asignar a propósito: con un
# formato totalmente válido podrían ser los de una persona real.

_NOMBRES = [
    "Adela",
    "Alba",
    "Amparo",
    "Andrés",
    "Ariadna",
    "Beatriz",
    "Benito",
    "Bruno",
    "Candela",
    "Carlos",
    "Casilda",
    "Celia",
    "César",
    "Clara",
    "Claudia",
    "Damián",
    "Darío",
    "Diana",
    "Elisa",
    "Elvira",
    "Emilio",
    "Esteban",
    "Fabián",
    "Félix",
    "Gabriel",
    "Gema",
    "Germán",
    "Gonzalo",
    "Héctor",
    "Hugo",
    "Irene",
    "Iván",
    "Jaime",
    "Julia",
    "Leandro",
    "Leonor",
    "Lorena",
    "Lucas",
    "Marcos",
    "Marina",
    "Martín",
    "Mateo",
    "Matilde",
    "Miriam",
    "Nicolás",
    "Noelia",
    "Olga",
    "Óscar",
    "Pablo",
    "Paula",
    "Raquel",
    "Rubén",
    "Samuel",
    "Sara",
    "Silvia",
    "Simón",
    "Sonia",
    "Tomás",
    "Valeria",
    "Víctor",
]
_APELLIDOS = [
    "Abellán",
    "Aguirre",
    "Alarcón",
    "Alfaro",
    "Aranda",
    "Arroyo",
    "Ballester",
    "Barrios",
    "Bermejo",
    "Bravo",
    "Bueno",
    "Calvo",
    "Cano",
    "Carmona",
    "Carrasco",
    "Castaño",
    "Cebrián",
    "Cobos",
    "Conde",
    "Cordero",
    "Cuesta",
    "Delgado",
    "Durán",
    "Escudero",
    "Esteve",
    "Franco",
    "Gallardo",
    "Garrido",
    "Guerrero",
    "Heredia",
    "Hidalgo",
    "Iglesias",
    "Jurado",
    "Lara",
    "Lozano",
    "Luna",
    "Manzano",
    "Marín",
    "Medina",
    "Méndez",
    "Merino",
    "Molina",
    "Montero",
    "Mora",
    "Navarro",
    "Nieto",
    "Ochoa",
    "Olmos",
    "Pardo",
    "Parra",
    "Pascual",
    "Peralta",
    "Plaza",
    "Prieto",
    "Quintana",
    "Redondo",
    "Robles",
    "Rojas",
    "Román",
    "Salas",
    "Santana",
    "Serrano",
    "Soler",
    "Soto",
    "Suárez",
    "Tapia",
    "Toledo",
    "Torres",
    "Trujillo",
    "Valero",
    "Vega",
    "Velasco",
    "Vidal",
    "Villar",
    "Zamora",
]
_VIA = ("Calle", "Avenida", "Plaza", "Paseo", "Camino")
_VIA_DE = (
    "del Ciprés", "de la Noria", "del Faro", "del Trébol", "de la Veleta", "del Cometa", "de los Abedules", "del Jacinto",
    "de la Brújula", "del Mirlo", "de las Amapolas", "del Cerezo", "de la Cigüeña", "del Horizonte", "del Violín",
)  # fmt: skip
_LUGAR = ("Villa", "Puebla", "Aldea", "Fuente", "Torre", "Monte", "Vega", "Campo", "Puerto", "Robledo")
_LUGAR_DE = (
    "Imaginaria", "Inventada", "Supuesta", "Ficticia", "Figurada", "Fingida", "Novelada", "Soñada", "Fabulada",
)  # fmt: skip


class _Ficticios:
    def __init__(self, azar: random.Random):
        self.azar = azar

    def _cifras(self, n: int) -> str:
        return "".join(str(self.azar.randrange(10)) for _ in range(n))

    def _otra(self, correcta: str, opciones: str) -> str:
        return self.azar.choice([c for c in opciones if c != correcta])

    def crear(self, infotipo: str) -> str:
        funcion = getattr(self, infotipo.lower(), None) if infotipo in ETIQUETAS else None
        return funcion() if funcion else f"FICTICIO-{self._cifras(6)}"

    def persona(self) -> str:
        return " ".join([self.azar.choice(_NOMBRES), *self.azar.sample(_APELLIDOS, 2)])

    def email(self) -> str:
        return f"usuario{self._cifras(6)}@example.com"

    def url(self) -> str:
        return f"https://www.example.com/{self._cifras(6)}"

    def telefono(self) -> str:
        return f"555 {self._cifras(3)} {self._cifras(3)}"  # ningún número español empieza por 55

    def domicilio(self) -> str:
        return f"{self.azar.choice(_VIA)} {self.azar.choice(_VIA_DE)}, {self.azar.randint(1, 999)}"

    def codigo_postal(self) -> str:
        return f"{self.azar.randint(53, 99)}{self._cifras(3)}"  # las provincias llegan hasta la 52

    def lugar(self) -> str:
        return f"{self.azar.choice(_LUGAR)} {self.azar.choice(_LUGAR_DE)} {self.azar.randint(1, 99)}"

    def organizacion(self) -> str:
        return f"Entidad Ficticia {self.azar.randint(1, 9999)}, S.L."

    def dni(self) -> str:
        n = self.azar.randrange(10**7, 10**8)
        return f"{n}{self._otra(letra_dni(n), 'TRWAGMYFPDXBNJZSQVHLCKE')}"

    def nie(self) -> str:
        n = self._cifras(7)
        return f"X{n}{self._otra(letra_dni(int(n)), 'TRWAGMYFPDXBNJZSQVHLCKE')}"

    def cif(self) -> str:
        n = self._cifras(7)
        return f"B{n}{self._otra(control_cif('B', n), '0123456789')}"

    def pasaporte(self) -> str:
        return f"XXX{self._cifras(6)}"

    def nss(self) -> str:
        n = f"{self.azar.randint(67, 99)}{self._cifras(8)}"  # provincias que no existen
        return f"{n}{(int(control_nss(n)) + self.azar.randint(1, 96)) % 97:02d}"

    def iban(self) -> str:
        return f"ES00 {' '.join(self._cifras(4) for _ in range(5))}"  # el control nunca es 00

    def ccc(self) -> str:
        oficina, cuenta = self._cifras(4), self._cifras(10)
        control = (int(control_ccc(f"0000{oficina}", cuenta)) + self.azar.randint(1, 99)) % 100
        return f"0000 {oficina} {control:02d} {cuenta}"

    def tarjeta(self) -> str:
        n = f"0000{self._cifras(11)}"
        n += self._otra(control_luhn(n), "0123456789")
        return " ".join(n[i : i + 4] for i in range(0, 16, 4))

    def _fecha(self, desde: int, hasta: int) -> str:
        return (
            f"{self.azar.randint(1, 28):02d}/{self.azar.randint(1, 12):02d}/{self.azar.randint(desde, hasta)}"
        )

    def fecha(self) -> str:
        return self._fecha(1950, 2049)

    def fecha_nacimiento(self) -> str:
        return self._fecha(1930, 2010)

    def matricula(self) -> str:
        return (
            f"{self._cifras(4)} {''.join(self.azar.choice('AEIOU') for _ in range(3))}"  # no llevan vocales
        )


# --- Transformación


@dataclass
class Entidad:
    infotipo: str
    sustituto: str
    originales: list[str] = field(default_factory=list)


@dataclass
class Transformado:
    texto: str
    tramos: list[tuple[int, int, str]]  # dónde ha quedado cada sustituto y su infotipo
    sustitutos: list[str]  # uno por hallazgo, en el mismo orden


class Sustituidor:
    """Asigna los sustitutos. Para que varios documentos sean coherentes, se usa el mismo o se parte de su estado."""

    def __init__(
        self,
        procedimiento: Procedimiento,
        modo: Modo,
        *,
        mascara: str = "asteriscos",
        etiquetas: dict[str, str] | None = None,
        entidades: dict[str, Entidad] | None = None,
        azar: random.Random | None = None,
    ):
        if modo not in MODOS[procedimiento]:
            raise ValueError("combinación de procedimiento y modo no válida")
        self.procedimiento, self.modo, self.mascara = procedimiento, modo, MASCARAS[mascara]
        self.etiquetas = ETIQUETAS | (etiquetas or {})
        self.entidades = {} if entidades is None else entidades  # se amplía, solo al pseudonimizar
        self._crear: Callable[[str], str] = _Ficticios(azar or random.SystemRandom()).crear
        self._usados = {self._clave(e.sustituto) for e in self.entidades.values()}
        self._numeros: dict[str, int] = {}
        for e in self.entidades.values():
            if m := re.fullmatch(r"\[(.+)_(\d+)\]", e.sustituto):
                self._numeros[m[1]] = max(self._numeros.get(m[1], 0), int(m[2]))

    @staticmethod
    def _clave(valor: str) -> str:
        return simplificar(valor)[0]

    def transformar(self, texto: str, hallazgos: Iterable[Hallazgo]) -> Transformado:
        """Los hallazgos deben estar ordenados y no solaparse, como los devuelve `analizar`."""
        hallazgos = list(hallazgos)
        self._simple = self._clave(texto)
        valores = [texto[h.inicio : h.fin] for h in hallazgos]
        personas = [v for h, v in zip(hallazgos, valores, strict=True) if h.infotipo == "PERSONA"]
        self._nombres = {p for v in personas for p in palabras_de_nombre(v)}
        partes, tramos, sustitutos, fin, largo = [], [], [], 0, 0
        for h, valor in zip(hallazgos, valores, strict=True):
            if h.inicio < fin:
                raise ValueError("los hallazgos se solapan")
            s = self._sustituto(h, valor)
            previo = texto[fin : h.inicio]
            partes += [previo, s]
            largo += len(previo)
            tramos.append((largo, largo + len(s), h.infotipo))
            largo += len(s)
            fin = h.fin
            sustitutos.append(s)
        return Transformado("".join([*partes, texto[fin:]]), tramos, sustitutos)

    def _sustituto(self, h: Hallazgo, valor: str) -> str:
        etiqueta = self.etiquetas.get(h.infotipo, h.infotipo)
        if self.procedimiento == Procedimiento.ANONIMIZAR:
            # Sin relación entre apariciones: ni siquiera se puede saber si dos se refieren a lo mismo.
            if self.modo == Modo.ENMASCARAR:
                return self.mascara
            return f"[{etiqueta}]" if self.modo == Modo.TOKENIZAR else self._ficticio(h)
        e = self.entidades.get(h.entidad)
        if e is None:
            s = self._token(etiqueta) if self.modo == Modo.TOKENIZAR else self._ficticio(h)
            self._usados.add(self._clave(s))
            e = self.entidades[h.entidad] = Entidad(h.infotipo, s)
        if valor not in e.originales:
            e.originales.append(valor)
        return e.sustituto

    def _token(self, etiqueta: str) -> str:
        n = self._numeros.get(etiqueta, 0) + 1
        # Si el documento ya contiene «[PER_1]», no se puede confundir con los nuevos.
        while self._clave(f"{etiqueta}{n}") in self._simple:
            n += 1
        self._numeros[etiqueta] = n
        return f"[{etiqueta}_{n}]"

    def _ficticio(self, h: Hallazgo) -> str:
        original = canonica(h.infotipo, h.entidad.partition(":")[2])
        for _ in range(1000):
            s = self._crear(h.infotipo)
            if h.infotipo == "PERSONA" and self._nombres & set(palabras_de_nombre(s)):
                continue
            # Ni el dato original, ni otro que esté en el documento, ni el sustituto de otro.
            if (
                canonica(h.infotipo, s) != original
                and self._clave(s) not in self._simple
                and self._clave(s) not in self._usados
            ):
                return s
        # Con tantos datos distintos que se agotan los ficticios del tipo, se pierde naturalidad, no seguridad.
        while self._clave(s := self._crear("")) in self._usados or self._clave(s) in self._simple:
            pass
        return s
