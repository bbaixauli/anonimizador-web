"""Tablas de datos con paginación, tamaño de página y ordenación por columnas (manual de estilos, §4.5).

Todo funciona con enlaces y formularios GET: sin JavaScript, y la dirección se puede guardar o compartir.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import FieldDoesNotExist
from django.core.paginator import Paginator
from django.db import models
from django.db.models import QuerySet
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

TAMANOS = (10, 25, 50, 100)
TAMANO = 25
# Parámetros de la tabla: el resto de la dirección (los filtros) se conserva en todos los enlaces.
PROPIOS = ("pagina", "tamano", "orden")


@dataclass(frozen=True)
class Columna:
    titulo: str
    # Campo por el que se ordena una consulta, o función que da la clave de cada fila de una lista. None: fija.
    orden: str | Callable[[Any], Any] | None = None
    numero: bool = False
    clave: str = ""  # nombre en la dirección; por defecto, el campo
    oculta: bool = False  # el título solo para lectores de pantalla, como el de una columna de acciones


class Tabla:
    def __init__(self, request, filas, columnas: list[Columna], orden: str, *, desempate: str = "-pk"):
        """`orden`: clave de la columna por defecto, con «-» delante si es descendente."""
        self.columnas = columnas
        self.parametros = request.GET.copy()
        self.tamano = _entero(request.GET.get("tamano"), TAMANO)
        if self.tamano not in TAMANOS:
            self.tamano = TAMANO
        ordenables = {self._clave(c): c for c in columnas if c.orden}
        pedido = request.GET.get("orden", "")
        self.defecto = orden
        self.orden = pedido if pedido.removeprefix("-") in ordenables else orden
        descendente = self.orden.startswith("-")
        # El orden por defecto puede ser un campo sin columna, como la fecha de creación.
        columna = ordenables.get(self.orden.removeprefix("-"), Columna("", self.orden.removeprefix("-")))
        if isinstance(filas, QuerySet):
            filas = filas.order_by(_criterio(filas, columna.orden, descendente), desempate)
        else:
            filas = sorted(filas, key=columna.orden, reverse=descendente)
        self.pagina = Paginator(filas, self.tamano).get_page(request.GET.get("pagina"))

    @staticmethod
    def _clave(c: Columna) -> str:
        return c.clave or (c.orden if isinstance(c.orden, str) else "")

    def url(self, **cambios) -> str:
        """Dirección con los cambios. Cambiar el orden o el tamaño vuelve a la primera página."""
        q = self.parametros.copy()
        if "orden" in cambios or "tamano" in cambios:
            q.pop("pagina", None)
        for k, v in cambios.items():
            q[k] = v
        if q.get("tamano") == str(TAMANO):
            q.pop("tamano")
        return f"?{q.urlencode()}"

    @property
    def cabeceras(self) -> list[dict]:
        actual, descendente = self.orden.removeprefix("-"), self.orden.startswith("-")
        resultado = []
        for c in self.columnas:
            clave = self._clave(c)
            cabecera = {
                "titulo": c.titulo, "numero": c.numero, "oculta": c.oculta, "url": "", "sentido": "", "accion": ""
            }  # fmt: skip
            if c.orden:
                if clave == actual:
                    cabecera["sentido"] = "descending" if descendente else "ascending"
                    siguiente = clave if descendente else f"-{clave}"
                else:
                    siguiente = clave
                cabecera["url"] = self.url(orden=siguiente)
                cabecera["accion"] = (
                    _("ordenar de mayor a menor")
                    if siguiente.startswith("-")
                    else _("ordenar de menor a mayor")
                )
            resultado.append(cabecera)
        return resultado

    @property
    def conservar(self) -> list[tuple[str, str]]:
        """Orden y tamaño elegidos, para que los formularios de filtros no los pierdan."""
        return [
            (k, str(v))
            for k, v, d in (("orden", self.orden, self.defecto), ("tamano", self.tamano, TAMANO))
            if v != d
        ]

    @property
    def ocultos(self) -> list[tuple[str, str]]:
        """Los demás parámetros, para el formulario del tamaño de página."""
        return [
            (k, v)
            for k in self.parametros
            for v in self.parametros.getlist(k)
            if k not in ("pagina", "tamano")
        ]

    @property
    def paginas(self) -> list[int | None]:
        """Números de página que se enlazan: la primera, la última y dos a cada lado de la actual."""
        n, total = self.pagina.number, self.pagina.paginator.num_pages
        visibles = sorted({1, total, *range(max(1, n - 2), min(total, n + 2) + 1)})
        resultado: list[int | None] = []
        for p in visibles:
            if resultado and p - resultado[-1] > 1:
                resultado.append(None)  # hueco
            resultado.append(p)
        return resultado

    @property
    def enlaces(self) -> list[dict]:
        return [
            {"numero": p, "url": self.url(pagina=p) if p else "", "actual": p == self.pagina.number}
            for p in self.paginas
        ]

    @property
    def anterior(self) -> str:
        return self.url(pagina=self.pagina.previous_page_number()) if self.pagina.has_previous() else ""

    @property
    def siguiente(self) -> str:
        return self.url(pagina=self.pagina.next_page_number()) if self.pagina.has_next() else ""

    @property
    def tamanos(self) -> tuple[int, ...]:
        return TAMANOS


def _criterio(filas: QuerySet, campo: str, descendente: bool):
    """Los textos, sin distinguir mayúsculas: «alfa» va antes que «Beta»."""
    try:
        texto = isinstance(filas.model._meta.get_field(campo), models.CharField | models.TextField)
    except FieldDoesNotExist:
        texto = False  # una anotación, como un recuento
    if not texto:
        return f"-{campo}" if descendente else campo
    return Lower(campo).desc() if descendente else Lower(campo).asc()


def _entero(valor, defecto: int) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return defecto
