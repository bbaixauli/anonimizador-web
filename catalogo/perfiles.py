"""Perfiles: lo que se elige en el paso «Qué datos ocultar», guardado para reutilizarlo."""

from .infotipos import disponibles
from .models import ListaExcepciones, Perfil, PerfilPorDefecto


def definicion(limpios: dict) -> dict:
    """Lo que se guarda, cifrado, a partir de los datos limpios del formulario."""
    return {
        "infotipos": list(limpios["infotipos"]),
        "listas": list(limpios.get("listas", [])),
        "excepciones": list(limpios["excepciones"]),
    }


def iniciales(perfil: Perfil) -> dict:
    d = perfil.abrir()
    return {
        "nombre": perfil.nombre,
        "infotipos": d.get("infotipos", []),
        "listas": d.get("listas", []),
        "excepciones": "\n".join(d.get("excepciones", [])),
    }


def visibles(usuario):
    """Los perfiles que puede elegir la persona: primero los suyos y después los globales."""
    return Perfil.objects.visibles(usuario).order_by("propietario", "nombre")


def para_el_asistente(perfil: Perfil | None, usuario) -> dict[str, list[str]]:
    """Datos del paso, como si se hubieran enviado, sin lo que ya no existe o la persona no puede usar.

    Sin perfil, todos los tipos de dato y ninguna excepción.
    """
    codigos = [c for _g, infotipos in disponibles(usuario) for c in infotipos]
    if perfil is None:
        return {"perfil": [""], "infotipos": codigos, "excepciones": [""]}
    d = perfil.abrir()
    listas = {str(x) for x in ListaExcepciones.objects.visibles(usuario).values_list("pk", flat=True)}
    return {
        "perfil": [str(perfil.pk)],
        "infotipos": [c for c in d.get("infotipos", []) if c in codigos],
        "listas": [x for x in d.get("listas", []) if x in listas],
        "excepciones": ["\n".join(d.get("excepciones", []))],
    }


def por_defecto(usuario) -> Perfil | None:
    return PerfilPorDefecto.de(usuario)
