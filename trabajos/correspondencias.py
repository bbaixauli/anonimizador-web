"""Tabla que relaciona los datos originales con sus seudónimos."""

import csv as _csv
import io
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict

from django.db import transaction

from catalogo.predefinidos import NOMBRES
from motor.sustitucion import Entidad
from nucleo.cifrado import cifrar, descifrar

from .errores import Cancelado
from .models import Correspondencias, Trabajo


def _contexto(pk) -> str:
    return f"correspondencias:{pk}"


def _abrir(c: Correspondencias) -> tuple[dict[str, Entidad], dict[str, str]]:
    """Las entidades y el nombre de cada infotipo, que se guarda por si el trabajo ya no lo conserva."""
    datos = json.loads(descifrar(c.datos, _contexto(c.pk)))
    return {clave: Entidad(**e) for clave, e in datos["entidades"].items()}, datos["nombres"]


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
        datos = _abrir(c)[0] if c else {}
        yield datos
        if datos:
            nombres = {k: i.get("nombre", k) for k, i in trabajo.abrir_privado().get("infotipos", {}).items()}
            entidades = {clave: asdict(e) for clave, e in datos.items()}
            texto = json.dumps({"entidades": entidades, "nombres": nombres}, ensure_ascii=False)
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
    entidades, nombres = _abrir(c)
    for e in entidades.values():
        nombre = nombres.get(e.infotipo) or str(NOMBRES.get(e.infotipo, e.infotipo))
        filas.writerows([_celda(e.sustituto), _celda(nombre), _celda(original)] for original in e.originales)
    return salida.getvalue().encode("utf-8-sig")
