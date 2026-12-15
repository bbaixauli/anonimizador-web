"""Explica por qué una persona puede entrar o no: si el directorio la encuentra, en qué grupos está y qué roles le
dan. Opcionalmente, comprueba su contraseña. No crea ni cambia ninguna cuenta.

Muestra datos del directorio (el DN y los grupos de la persona) solo en la terminal; no los registra.
"""

import getpass

import ldap
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django_auth_ldap.backend import _LDAPUser

from usuarios.ldap import AccesoLDAP, ServicioNoDisponible, bases_inexistentes, grupos_con_problemas, motivo
from usuarios.roles import DAN_ACCESO


class Command(BaseCommand):
    help = "Comprueba cómo ve el directorio a una persona: si la encuentra, sus grupos y sus roles."

    def add_arguments(self, parser):
        parser.add_argument("usuario", help="El nombre con el que entra en la aplicación")
        parser.add_argument("--clave", action="store_true", help="Pide también su contraseña y la comprueba")

    def handle(self, *args, usuario, clave, **opciones):
        if not getattr(settings, "AUTH_LDAP_SERVER_URI", ""):
            raise CommandError("No hay directorio configurado: falta LDAP_SERVIDOR.")
        backend = AccesoLDAP()
        persona = _LDAPUser(backend, username=usuario)
        try:
            bases = bases_inexistentes(persona.connection)
            grupos = grupos_con_problemas(persona.connection) if not bases else []
        except ldap.LDAPError as e:
            raise CommandError(f"El directorio no responde: {motivo(e)}") from None
        if bases:
            raise CommandError("\n".join(bases))
        # Un grupo mal configurado no impide comprobar los demás: se avisa y se sigue.
        for problema in grupos:
            self.stdout.write(self.style.WARNING(problema))
        if not grupos:
            self.stdout.write("Los grupos de LDAP_GRUPOS_* existen y la búsqueda de grupos los encuentra.")
        try:
            dn = persona.dn
        except ServicioNoDisponible as e:
            raise CommandError(f"El directorio no responde: {motivo(e.__cause__)}") from None
        self.stdout.write(
            f"Búsqueda: {settings.AUTH_LDAP_USER_SEARCH.filterstr} en {settings.AUTH_LDAP_USER_SEARCH.base_dn}"
        )
        if dn is None:
            filtro, atributo = settings.AUTH_LDAP_USER_SEARCH.filterstr, settings.AUTH_LDAP_ATRIBUTO_USUARIO
            if f"({atributo.lower()}=" not in filtro.lower():
                self.stdout.write(
                    self.style.WARNING(
                        f"El filtro no busca por {atributo}: LDAP_FILTRO_USUARIOS sustituye a LDAP_ATRIBUTO_USUARIO. "
                        f"Déjalo vacío o usa ({atributo}=%(user)s)."
                    )
                )
            raise CommandError(
                "No se encuentra a la persona: la aplicación diría «El usuario o la contraseña no son correctos». "
                "Revisa LDAP_BASE_USUARIOS y LDAP_ATRIBUTO_USUARIO (en Active Directory, sAMAccountName) o "
                "LDAP_FILTRO_USUARIOS (por ejemplo, (userPrincipalName=%(user)s) si se entra con usuario@dominio)."
            )
        self.stdout.write(f"Encontrada: {dn}")
        atributo = settings.AUTH_LDAP_ATRIBUTO_USUARIO
        if not persona.attrs.get(atributo):
            raise CommandError(
                f"No tiene el atributo {atributo}: la aplicación no podría entrar. Revisa LDAP_ATRIBUTO_USUARIO."
            )
        self.stdout.write(f"Cuenta en la aplicación: {persona.attrs[atributo][0].lower()}")

        try:
            suyos = sorted(persona.group_dns)
        except ServicioNoDisponible as e:
            raise CommandError(f"No se pueden leer sus grupos: {motivo(e.__cause__)}") from None
        self.stdout.write(f"Grupos encontrados en {settings.AUTH_LDAP_GROUP_SEARCH.base_dn}: {len(suyos)}")
        for g in suyos:
            self.stdout.write(f"  {g}")
        roles = backend._roles(persona)
        self.stdout.write("Roles: " + (", ".join(str(r) for r in roles) or "ninguno"))
        if not DAN_ACCESO.intersection(roles):
            configurados = sorted({g for gs in settings.AUTH_LDAP_GRUPOS_POR_ROL.values() for g in gs})
            self.stdout.write(
                self.style.WARNING(
                    "No está en ningún grupo que dé acceso: la aplicación diría que no tiene permiso. Grupos "
                    "configurados (normalizados):\n  " + "\n  ".join(configurados)
                )
            )
            if not settings.AUTH_LDAP_GROUP_TYPE.__class__.__name__.startswith("Nested"):
                self.stdout.write("Si está en ellos a través de otro grupo, pon LDAP_GRUPOS_ANIDADOS=1.")
            if not suyos:
                self.stdout.write(
                    "No se le encuentra ningún grupo: revisa LDAP_BASE_GRUPOS y LDAP_FILTRO_GRUPOS. En Active "
                    "Directory, el grupo principal (Domain Users) no cuenta."
                )

        if clave:
            try:
                persona._bind_as(dn, getpass.getpass("Contraseña: "), sticky=False)
            except ldap.INVALID_CREDENTIALS:
                raise CommandError("El directorio rechaza la contraseña.") from None
            except ldap.LDAPError as e:
                raise CommandError(f"No se puede comprobar la contraseña: {motivo(e)}") from None
            self.stdout.write(self.style.SUCCESS("La contraseña es correcta."))
