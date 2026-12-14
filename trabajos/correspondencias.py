"""Tabla que relaciona los datos originales con sus seudónimos."""

import csv as _csv
import io
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict

from django.db import transaction

from motor.sustitucion import Entidad
from nucleo.cifrado import cifrar, descifrar

from .errores import Cancelado
from .models import Correspondencias, Trabajo


def _contexto(pk) -> str:
    return f"correspondencias:{pk}"


def _abrir(c: Correspondencias) -> dict[str, Entidad]:
    datos = json.loads(descifrar(c.datos, _contexto(c.pk)))
    return {clave: Entidad(**e) for clave, e in datos.items()}


@contextmanager
def entidades(trabajo: Trabajo) -> Iterator[dict[str, Entidad]]:
    """Seudónimos ya asignados en el trabajo. Lo que se añada al diccionario se guarda al salir.

    Mientras tanto, los demás documentos del trabajo esperan: así no asignan dos seudónimos al mismo dato. Por eso
    dentro solo se debe transformar, no detectar.
    """
    with transaction.atomic():
        if not Trabajo.objects.select_for_update().filter(pk=trabajo.pk, estado__in=Trabajo.ACTIVOS).exists():
            raise Cancelado
        c = Correspondencias.objects.filter(pk=trabajo.pk).first()
        datos = _abrir(c) if c else {}
        yield datos
        if datos:
            texto = json.dumps({clave: asdict(e) for clave, e in datos.items()}, ensure_ascii=False)
            cifrado = cifrar(texto.encode(), _contexto(trabajo.pk))
            Correspondencias.objects.update_or_create(trabajo=trabajo, defaults={"datos": cifrado})


def _celda(valor: str) -> str:
    """Evita que la hoja de cálculo interprete como fórmula un texto del documento."""
    return f"'{valor}" if valor.startswith(("=", "+", "-", "@", "\t", "\r")) else valor


def csv(c: Correspondencias) -> bytes:
    """Una fila por cada forma en que aparece el dato. Con marca de orden y «;» para abrirlo con Excel en español."""
    salida = io.StringIO()
    filas = _csv.writer(salida, delimiter=";")
    filas.writerow(["Seudónimo", "Tipo de dato", "Dato original"])
    for e in _abrir(c).values():
        filas.writerows([_celda(e.sustituto), e.infotipo, _celda(original)] for original in e.originales)
    return salida.getvalue().encode("utf-8-sig")
