"""Qué puede hacer cada rol. Los grupos del directorio que dan cada uno se configuran por entorno."""

from enum import StrEnum

from ldap.dn import dn2str, str2dn


def normalizar_dn(dn: str) -> str:
    return dn2str(str2dn(dn.strip())).lower()


class Permiso(StrEnum):
    CREAR_TRABAJOS = "usuarios.crear_trabajos"
    DESCARGAR_CORRESPONDENCIAS = "usuarios.descargar_correspondencias"
    ADMINISTRAR = "usuarios.administrar"
    CONSULTAR_AUDITORIA = "usuarios.consultar_auditoria"


class Rol(StrEnum):
    USUARIO = "usuario"
    ADMINISTRADOR = "administrador"
    AUDITOR = "auditor"
    CORRESPONDENCIAS = "correspondencias"


# Los roles no se incluyen unos a otros: administrar no permite crear trabajos ni consultar la auditoría.
# Quien necesite varios debe estar en los grupos de cada uno. Ningún permiso da acceso a trabajos ajenos.
PERMISOS = {
    Rol.USUARIO: {Permiso.CREAR_TRABAJOS},
    Rol.ADMINISTRADOR: {Permiso.ADMINISTRAR},
    Rol.AUDITOR: {Permiso.CONSULTAR_AUDITORIA},
    Rol.CORRESPONDENCIAS: {Permiso.DESCARGAR_CORRESPONDENCIAS},
}

# El resto solo amplía lo que puede hacer alguien que ya tiene acceso.
DAN_ACCESO = {Rol.USUARIO, Rol.ADMINISTRADOR, Rol.AUDITOR}
