from django.apps import AppConfig


class AuditoriaConfig(AppConfig):
    name = "auditoria"
    verbose_name = "auditoría"

    def ready(self):
        from . import sesiones  # noqa: F401  (registra las señales)
