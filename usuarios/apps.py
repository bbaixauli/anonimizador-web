from django.apps import AppConfig


class UsuariosConfig(AppConfig):
    name = "usuarios"
    verbose_name = "usuarios"

    def ready(self):
        from . import ldap, sesion  # noqa: F401  (registran las señales)
