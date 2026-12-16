"""Menú principal y submenú de la administración, con la página actual marcada."""

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from usuarios.roles import Permiso

ANONIMIZAR = {"inicio", "texto", "documento", "lote"}
TRABAJOS = {"mis_trabajos", "trabajo", "revisar"}
AJUSTES = {"infotipos", "infotipo", "borrar_infotipo", "listas", "lista", "borrar_lista", "perfiles", "perfil",
           "perfil_por_defecto", "borrar_perfil"}  # fmt: skip
CONFIGURACION = {"configuracion", "conexion"}
AUDITORIA = {"auditoria", "informe_consumo"}
CUADRO = {"cuadro"}


def _configuracion(vista: str) -> bool:
    return vista in CONFIGURACION or vista.endswith("_globales")


def navegacion(request) -> dict:
    """Entradas como (dirección, título, actual, clave). Sin sesión, no hay menú."""
    usuario = getattr(request, "user", None)
    if usuario is None or not usuario.is_authenticated:
        return {}
    coincidencia = getattr(request, "resolver_match", None)
    vista = (coincidencia.url_name if coincidencia else "") or ""
    administra, audita = usuario.has_perm(Permiso.ADMINISTRAR), usuario.has_perm(Permiso.CONSULTAR_AUDITORIA)
    administracion = []
    if administra:
        administracion.append(
            (reverse("configuracion"), _("Configuración"), _configuracion(vista), "configuracion")
        )
    if audita:
        administracion.append((reverse("auditoria"), _("Auditoría"), vista in AUDITORIA, "auditoria"))
    if administra or audita:
        administracion.append((reverse("cuadro"), _("Cuadro de mando"), vista in CUADRO, "cuadro"))
    en_administracion = any(e[2] for e in administracion)
    menu = []
    if usuario.has_perm(Permiso.CREAR_TRABAJOS):
        menu += [
            (reverse("inicio"), _("Anonimizar"), vista in ANONIMIZAR, "anonimizar"),
            (reverse("mis_trabajos"), _("Mis trabajos"), vista in TRABAJOS, "trabajos"),
            (reverse("infotipos"), _("Mis ajustes"), vista in AJUSTES, "ajustes"),
        ]
    else:
        menu.append((reverse("inicio"), _("Inicio"), vista == "inicio", "inicio"))
    if administracion:
        menu.append((administracion[0][0], _("Administración"), en_administracion, "administracion"))
    return {"menu": menu, "administracion": administracion if en_administracion else []}
