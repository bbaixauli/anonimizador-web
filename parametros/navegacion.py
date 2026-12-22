"""Menú lateral de las páginas de configuración, personales o de la administración."""

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .secciones import SECCIONES


def lateral(request, administracion: bool) -> list[tuple[str, str, bool]]:
    """Dirección, título y si es la página actual o una que depende de ella."""
    if administracion:
        enlaces = [(reverse("configuracion", args=[n]), s.titulo) for n, s in SECCIONES.items()]
        enlaces += [
            (reverse("entorno"), _("Entorno del servidor")),
            (reverse("logos_permitidos"), _("Logos permitidos")),
            (reverse("infotipos_globales"), _("Tipos de dato globales")),
            (reverse("listas_globales"), _("Excepciones globales")),
            (reverse("perfiles_globales"), _("Perfiles globales")),
        ]
    else:
        enlaces = [(reverse("infotipos"), _("Mis tipos de dato")), (reverse("listas"), _("Mis excepciones"))]
        enlaces.append((reverse("perfiles"), _("Mis perfiles")))
    ruta = request.path
    return [
        (url, titulo, ruta == url or (ruta.startswith(url) and url.count("/") > 3)) for url, titulo in enlaces
    ]
