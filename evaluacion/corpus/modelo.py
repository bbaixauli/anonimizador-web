"""Documento anotado: bloques de texto con marcas que conservan su posición."""

from dataclasses import dataclass, field
from string import Formatter

PREDEFINIDOS = (
    "PERSONA", "EMAIL", "TELEFONO", "DOMICILIO", "CODIGO_POSTAL",
    "DNI", "NIE", "CIF", "PASAPORTE", "NSS",
    "IBAN", "CCC", "TARJETA",
    "ORGANIZACION", "URL", "CSV",
    "FECHA_NACIMIENTO", "FECHA", "LUGAR",
)  # fmt: skip
PROPIOS = ("EXPEDIENTE", "EMPLEADO", "HISTORIA_CLINICA", "MATRICULA")

POSITIVO, NEGATIVO, OPCIONAL = "positivo", "negativo", "opcional"


@dataclass
class Marca:
    infotipo: str
    valor: str
    clase: str = POSITIVO
    motivo: str = ""


def si(infotipo: str, valor: str) -> Marca:
    """Dato que se debe detectar."""
    return Marca(infotipo, valor)


def no(infotipo: str, valor: str, motivo: str) -> Marca:
    """Texto que parece un dato del infotipo y no lo es."""
    return Marca(infotipo, valor, NEGATIVO, motivo)


def quiza(infotipo: str, valor: str, motivo: str) -> Marca:
    """Caso dudoso: no cuenta ni como acierto ni como error."""
    return Marca(infotipo, valor, OPCIONAL, motivo)


@dataclass
class Anotacion:
    infotipo: str
    valor: str
    clase: str
    motivo: str
    inicio: int
    fin: int
    zonas: list[dict] = field(default_factory=list)  # {"pagina": int, "cuad": [[x, y] * 4]}


@dataclass
class Celda:
    texto: str
    inicio: int
    anotaciones: list[Anotacion]


@dataclass
class Bloque:
    estilo: str  # titulo | parrafo | fila | pie
    celdas: list[Celda]


class Documento:
    def __init__(self, id: str, tipo: str):
        self.id, self.tipo = id, tipo
        self.bloques: list[Bloque] = []
        self.texto = ""

    @property
    def anotaciones(self) -> list[Anotacion]:
        return [a for b in self.bloques for c in b.celdas for a in c.anotaciones]

    def _celda(self, plantilla: str, marcas: dict[str, Marca]) -> Celda:
        inicio = len(self.texto)
        anotaciones = []
        for literal, nombre, _, _ in Formatter().parse(plantilla):
            self.texto += literal
            if nombre:
                m = marcas[nombre]
                a = len(self.texto)
                self.texto += m.valor
                anotaciones.append(Anotacion(m.infotipo, m.valor, m.clase, m.motivo, a, len(self.texto)))
        return Celda(self.texto[inicio:], inicio, anotaciones)

    def bloque(self, estilo: str, *plantillas: str, **marcas: Marca) -> None:
        if self.texto:
            self.texto += "\n"
        celdas = []
        for i, plantilla in enumerate(plantillas):
            if i:
                self.texto += "\t"
            celdas.append(self._celda(plantilla, marcas))
        self.bloques.append(Bloque(estilo, celdas))

    def titulo(self, texto: str, **m: Marca) -> None:
        self.bloque("titulo", texto, **m)

    def p(self, texto: str, **m: Marca) -> None:
        self.bloque("parrafo", texto, **m)

    def fila(self, *celdas: str, **m: Marca) -> None:
        self.bloque("fila", *celdas, **m)

    def pie(self, texto: str, **m: Marca) -> None:
        self.bloque("pie", texto, **m)
