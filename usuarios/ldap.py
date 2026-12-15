"""Acceso con las credenciales corporativas."""

import ldap
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.db import transaction
from django.dispatch import receiver
from django_auth_ldap.backend import LDAPBackend, _LDAPUser, ldap_error

from .models import Usuario
from .roles import DAN_ACCESO, PERMISOS, Rol, normalizar_dn


def motivo(e) -> str:
    """Por qué falla el directorio, con su descripción: «Can't contact LDAP server», «Invalid credentials»…"""
    if isinstance(e, ldap.LDAPError) and e.args and isinstance(e.args[0], dict):
        info = e.args[0]
        texto = " — ".join(str(info[k]) for k in ("desc", "info") if info.get(k)) or type(e).__name__
        if isinstance(e, ldap.NO_SUCH_OBJECT):
            texto += f" (el directorio solo encuentra hasta «{info.get('matched') or 'la raíz'}»)"
        return texto
    return type(e).__name__ if e is not None else "desconocido"


def bases_inexistentes(conexion) -> list[str]:
    """Las bases de búsqueda de usuarios y grupos que no existen en el directorio, explicadas."""
    salida = []
    for variable, busqueda in (
        ("LDAP_BASE_USUARIOS", settings.AUTH_LDAP_USER_SEARCH),
        ("LDAP_BASE_GRUPOS", settings.AUTH_LDAP_GROUP_SEARCH),
    ):
        try:
            conexion.search_s(busqueda.base_dn, ldap.SCOPE_BASE, attrlist=["1.1"])
        except ldap.NO_SUCH_OBJECT as e:
            hasta = (e.args[0] if e.args and isinstance(e.args[0], dict) else {}).get("matched") or "la raíz"
            salida.append(
                f"{variable} «{busqueda.base_dn}» no existe: el directorio solo encuentra hasta «{hasta}»"
            )
    return salida


def grupos_con_problemas(conexion) -> list[str]:
    """Los grupos de LDAP_GRUPOS_* con los que nadie conseguiría el rol, explicados: no existen, están fuera de
    LDAP_BASE_GRUPOS o no cumplen LDAP_FILTRO_GRUPOS. En los dos últimos casos el grupo existe, pero la búsqueda
    de los grupos de cada persona no lo encuentra nunca."""
    busqueda = settings.AUTH_LDAP_GROUP_SEARCH
    base = normalizar_dn(busqueda.base_dn)
    salida = []
    for rol, grupos in settings.AUTH_LDAP_GRUPOS_POR_ROL.items():
        variable = f"LDAP_GRUPOS_{Rol(rol).name}"
        for dn in sorted(grupos):
            try:
                existe = conexion.search_s(dn, ldap.SCOPE_BASE, attrlist=["1.1"])
                cumple = existe and conexion.search_s(
                    dn, ldap.SCOPE_BASE, busqueda.filterstr, attrlist=["1.1"]
                )
            except ldap.NO_SUCH_OBJECT:
                salida.append(f"{variable}: no existe el grupo «{dn}»")
                continue
            if dn != base and not dn.endswith("," + base):
                salida.append(
                    f"{variable}: el grupo «{dn}» está fuera de LDAP_BASE_GRUPOS «{busqueda.base_dn}»"
                )
            elif not cumple:
                salida.append(
                    f"{variable}: el grupo «{dn}» no cumple LDAP_FILTRO_GRUPOS «{busqueda.filterstr}»"
                )
    return salida


class SinPermiso(Exception):
    """Las credenciales son correctas, pero la cuenta no puede usar la aplicación."""


class ServicioNoDisponible(Exception):
    """No se han podido comprobar las credenciales."""


class AccesoLDAP(LDAPBackend):
    def get_or_build_user(self, username, ldap_user):
        """Se llama con la contraseña ya comprobada y antes de guardar nada."""
        if not DAN_ACCESO.intersection(self._roles(ldap_user)):
            raise SinPermiso
        # El directorio puede ignorar mayúsculas, tildes o espacios: se usa el nombre que tiene guardado,
        # para que cada persona tenga una sola cuenta.
        try:
            username = ldap_user.attrs[self.settings.ATRIBUTO_USUARIO][0].lower()
        except LookupError as e:
            raise ServicioNoDisponible from e
        usuario, nuevo = super().get_or_build_user(username, ldap_user)
        # Sin esto, quien tuviera en el directorio el nombre de la cuenta de emergencia entraría en ella.
        if not nuevo and usuario.has_usable_password():
            raise SinPermiso
        return usuario, nuevo

    def authenticate_ldap_user(self, ldap_user, password):
        with transaction.atomic():
            usuario = super().authenticate_ldap_user(ldap_user, password)
            if usuario:
                usuario.groups.set(Group.objects.get_or_create(name=rol)[0] for rol in self._roles(ldap_user))
        return usuario

    def _roles(self, ldap_user) -> list[Rol]:
        """Los grupos se comparan por DN: el nombre se puede repetir en otra rama del directorio."""
        suyos = {normalizar_dn(dn) for dn in ldap_user.group_dns}
        return [rol for rol, grupos in self.settings.GRUPOS_POR_ROL.items() if grupos & suyos]

    def get_all_permissions(self, user, obj=None):
        """Los de los roles que tenía al entrar. Salen del código, no de las tablas de permisos de Django."""
        if not user.is_active or user.is_anonymous or obj is not None:
            return set()
        if not hasattr(user, "_permisos_por_rol"):
            nombres = user.groups.values_list("name", flat=True)
            user._permisos_por_rol = {str(p) for n in nombres if n in PERMISOS for p in PERMISOS[n]}
        return user._permisos_por_rol

    def get_user(self, user_id):
        return Usuario.objects.filter(pk=user_id, is_active=True).first()


# Opciones propias, que se leen como AUTH_LDAP_*
AccesoLDAP.default_settings = {"ATRIBUTO_USUARIO": "uid", "GRUPOS_POR_ROL": {}}


@receiver(ldap_error, sender=AccesoLDAP)
def _avisar(sender, exception, **kwargs):
    """Por defecto, un fallo del directorio se confunde con una contraseña incorrecta."""
    raise ServicioNoDisponible from exception


VIGENCIA = 300  # segundos que se da por buena la comprobación en el directorio


def sigue_con_acceso(usuario: Usuario, rol: Rol = Rol.USUARIO) -> bool:
    """La cuenta sigue en el directorio y en un grupo del rol. Para lo que no pasa por el acceso con contraseña,
    como los tokens de la API: una baja en el directorio debe cortar también ese acceso.

    El resultado se guarda unos minutos para no consultar el directorio en cada petición. Las cuentas locales
    (sin directorio) dependen solo de que estén activas.
    """
    if not usuario.is_active:
        return False
    if not getattr(settings, "AUTH_LDAP_SERVER_URI", "") or usuario.has_usable_password():
        return usuario.groups.filter(name=rol).exists()
    clave = f"acceso-ldap:{usuario.pk}:{rol}"
    if cache.get(clave):
        return True
    backend = AccesoLDAP()
    try:
        ldap_user = _LDAPUser(backend, username=usuario.username)
        vigente = ldap_user.dn is not None and rol in backend._roles(ldap_user)
    except ServicioNoDisponible:
        vigente = False
    # Solo se guarda lo positivo: si el directorio no responde, se deniega y se vuelve a preguntar enseguida.
    if vigente:
        cache.set(clave, True, VIGENCIA)
    return vigente
