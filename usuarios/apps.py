import logging

from django.apps import AppConfig
from django.conf import settings

log = logging.getLogger(__name__)


class UsuariosConfig(AppConfig):
    name = "usuarios"
    verbose_name = "usuarios"

    def ready(self):
        from . import ldap, sesion  # noqa: F401  (registran las señales)

        servidores = getattr(settings, "AUTH_LDAP_SERVER_URI", "").split()
        if any(s.startswith("ldap://") for s in servidores) and not settings.AUTH_LDAP_START_TLS:
            log.warning(
                "LA CONEXIÓN CON LDAP NO ESTÁ CIFRADA: las contraseñas de los usuarios viajan en claro por la "
                "red. Usa ldaps:// o LDAP_STARTTLS=1."
            )
