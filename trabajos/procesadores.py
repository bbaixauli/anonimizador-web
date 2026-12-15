"""Función que procesa los documentos de cada tipo de trabajo.

Recibe el documento y `avanzar(porcentaje)`, que debe llamar con frecuencia: lanza `Cancelado` si ya no hay
que seguir. Devuelve los contenidos que hay que conservar, el resumen y los avisos.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from .models import Contenido, Documento


@dataclass
class Salida:
    contenidos: dict[Contenido.Tipo, bytes | str | list | dict]
    resumen: dict[str, int] = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)
    uso: dict[str, int] = field(
        default_factory=dict
    )  # páginas, caracteres y tokens (ver `consumo.confirmar`)
    pendiente: bool = False  # espera la revisión de su propietario: ver `trabajos.revision`


PROCESADORES: dict[str, Callable[[Documento, Callable[[int], None]], Salida]] = {}
