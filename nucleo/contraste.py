"""Contraste entre colores según WCAG 2.1 (luminancia relativa)."""

import re

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def luminancia(color: str) -> float:
    def canal(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (canal(c) for c in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    claro, oscuro = sorted((luminancia(a), luminancia(b)), reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


def mezclar(a: str, b: str, parte: float) -> str:
    """Como `color-mix(in srgb, a parte, b)` de CSS: `parte` de `a` y el resto de `b`."""
    return "#" + "".join(
        f"{round(x * parte + y * (1 - parte)):02x}" for x, y in zip(_rgb(a), _rgb(b), strict=True)
    )


TEXTO, CONTROL = 4.5, 3.0  # WCAG 1.4.3 y 1.4.11


def parejas(c: dict, oscuro: bool = False) -> list[dict]:
    """Los colores que se ven uno sobre otro en la aplicación, con su contraste y el mínimo exigido.

    `c` tiene los colores de la sección «Apariencia» (los del modo claro o los del oscuro, sin el prefijo).
    Los fondos de los estados, el resaltado y el rojo de peligro al pasar se calculan como en `estilo.css` y
    `nucleo.apariencia`: en el modo oscuro, ese rojo se aclara en vez de oscurecerse.
    """
    from django.utils.translation import gettext as _

    peligro_oscuro = mezclar(c["error"], "#ffffff" if oscuro else "#000000", 0.75)
    sobre_cabecera = c.get("sobre_cabecera") or c["sobre_marca"]

    fondo_de = {
        "error": mezclar(c["error"], c["fondo"], 0.07),
        "exito": mezclar(c["exito"], c["fondo"], 0.07),
        "aviso": mezclar(c["aviso"], c["fondo"], 0.08),
        "info": mezclar(c["info"], c["fondo"], 0.07),
    }
    lista = [
        (_("Texto sobre el fondo"), c["texto"], c["fondo"], TEXTO),
        (_("Texto sobre el fondo alternativo (pie y tablas)"), c["texto"], c["fondo_alt"], TEXTO),
        (_("Texto sobre la marca suave (menú activo)"), c["texto"], c["marca_suave"], TEXTO),
        (_("Texto secundario sobre el fondo"), c["texto_secundario"], c["fondo"], TEXTO),
        (_("Texto secundario sobre el fondo alternativo"), c["texto_secundario"], c["fondo_alt"], TEXTO),
        (_("Enlace sobre el fondo"), c["enlace"], c["fondo"], TEXTO),
        (_("Enlace sobre el fondo alternativo"), c["enlace"], c["fondo_alt"], TEXTO),
        (_("Marca sobre el fondo (botón secundario)"), c["marca"], c["fondo"], TEXTO),
        (_("Marca oscura sobre la marca suave (botón secundario al pasar)"), c["marca_oscuro"], c["marca_suave"], TEXTO),
        (_("Texto sobre la marca (botón primario)"), c["sobre_marca"], c["marca"], TEXTO),
        (_("Texto sobre la marca oscura (botón primario al pasar)"), c["sobre_marca"], c["marca_oscuro"], TEXTO),
        (_("Texto sobre la cabecera"), sobre_cabecera, c["cabecera"], TEXTO),
        (_("Texto sobre el error (botón de peligro)"), c["sobre_marca"], c["error"], TEXTO),
        (_("Texto sobre el botón de peligro al pasar"), c["sobre_marca"], peligro_oscuro, TEXTO),
        (_("Botón de peligro secundario al pasar"), peligro_oscuro, fondo_de["error"], TEXTO),
        (_("Error sobre el fondo"), c["error"], c["fondo"], TEXTO),
        (_("Error sobre su aviso"), c["error"], fondo_de["error"], TEXTO),
        (_("Éxito sobre su aviso"), c["exito"], fondo_de["exito"], TEXTO),
        (_("Advertencia sobre su aviso"), c["aviso"], fondo_de["aviso"], TEXTO),
        (_("Información sobre su aviso"), c["info"], fondo_de["info"], TEXTO),
        (_("Texto sobre el resaltado del resultado"), c["texto"], mezclar(c["aviso"], c["fondo"], 0.18), TEXTO),
        (_("Borde de los controles sobre el fondo"), c["borde_control"], c["fondo"], CONTROL),
        (_("Foco sobre el fondo"), c["foco"], c["fondo"], CONTROL),
    ]  # fmt: skip
    return [
        {"pareja": titulo, "contraste": (r := contraste(a, b)), "minimo": minimo, "cumple": r >= minimo}
        for titulo, a, b, minimo in lista
    ]
