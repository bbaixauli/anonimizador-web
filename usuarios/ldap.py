"""Acceso con las credenciales corporativas."""

from django.contrib.auth.models import Group
from django.db import transaction
from django.dispatch import receiver
from django_auth_ldap.backend import LDAPBackend, ldap_error

from .models import Usuario
from .roles import DAN_ACCESO, PERMISOS, Rol, normalizar_dn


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
