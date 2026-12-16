from types import SimpleNamespace

from django.db import transaction

from .models import Parametro
from .secciones import SECCIONES


def _defectos(nombre: str) -> dict:
    return {k: "" if c.initial is None else c.initial for k, c in SECCIONES[nombre].base_fields.items()}


def leer(nombre: str) -> SimpleNamespace:
    """Parámetros vigentes de una sección: `leer("modelo").espera`."""
    valores = _defectos(nombre)
    for clave, valor in Parametro.objects.filter(clave__startswith=f"{nombre}.").values_list(
        "clave", "valor"
    ):
        campo = clave.partition(".")[2]
        if campo in valores:  # puede quedar alguno de una versión anterior
            valores[campo] = valor
    return SimpleNamespace(**valores)


@transaction.atomic
def guardar(nombre: str, valores: dict, usuario=None) -> list[str]:
    """Guarda los cambios y devuelve las claves modificadas. Solo se guarda lo distinto del valor por defecto."""
    actuales, defectos, cambios = vars(leer(nombre)), _defectos(nombre), []
    for campo, valor in valores.items():
        if campo not in defectos:
            raise KeyError(campo)
        if valor == actuales[campo]:
            continue
        clave = f"{nombre}.{campo}"
        if valor == defectos[campo]:
            Parametro.objects.filter(clave=clave).delete()
        else:
            Parametro.objects.update_or_create(clave=clave, defaults={"valor": valor, "por": usuario})
        cambios.append(clave)
    if cambios and nombre == "apariencia":
        from nucleo.apariencia import olvidar

        olvidar()
    return cambios
