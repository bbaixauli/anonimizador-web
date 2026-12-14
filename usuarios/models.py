from django.contrib.auth.models import AbstractUser


class Usuario(AbstractUser):
    """Modelo propio desde el principio: cambiarlo con datos ya guardados es muy costoso."""
