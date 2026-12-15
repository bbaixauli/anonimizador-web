"""Infotipos que puede elegir cada persona, con lo que necesita el proceso para detectarlos."""

from django.utils.translation import gettext as _

from motor.infotipos import INFOTIPOS
from motor.sustitucion import ETIQUETAS
from parametros.valores import leer

from .models import InfotipoPropio
from .predefinidos import GRUPOS


def descripcion_para_el_modelo(datos: dict) -> str:
    texto = datos["descripcion"]
    if datos.get("ejemplos"):
        texto += ". Ejemplos: " + ", ".join(datos["ejemplos"])
    return texto


def disponibles(usuario) -> list[tuple[str, dict[str, dict]]]:
    """Por grupos: los predefinidos que no se han desactivado y los propios activos, globales o de la persona.

    Sin `usuario`, solo los globales.
    """
    desactivados = set(leer("infotipos").desactivados)
    grupos = []
    for grupo, infotipos in GRUPOS:
        elegibles = {
            c: {"nombre": str(n), "etiqueta": ETIQUETAS[c], "descripcion": INFOTIPOS[c].descripcion}
            for c, n in infotipos.items()
            if c not in desactivados
        }
        if elegibles:
            grupos.append((str(grupo), elegibles))
    propios = {}
    propios_visibles = (
        InfotipoPropio.objects.visibles(usuario) if usuario else InfotipoPropio.objects.del_ambito(None)
    )
    for i in propios_visibles.filter(activo=True):
        d = i.abrir()
        propios[i.codigo] = {
            "nombre": i.nombre,
            "etiqueta": i.etiqueta,
            "descripcion": descripcion_para_el_modelo(d) if d.get("descripcion") else "",
            "patrones": d.get("patrones", []),
            "terminos": d.get("terminos", []),
            "contexto": d.get("contexto", []),
        }
    if propios:
        grupos.append((_("Propios"), propios))
    return grupos


def todos(usuario) -> dict[str, dict]:
    return {c: d for _grupo, infotipos in disponibles(usuario) for c, d in infotipos.items()}
