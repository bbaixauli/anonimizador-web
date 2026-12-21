from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q


class Usuario(AbstractUser):
    """Modelo propio desde el principio: cambiarlo con datos ya guardados es muy costoso."""

    # La cuenta en el proveedor OpenID Connect: el identificador (`sub`) no cambia aunque cambie el nombre.
    oidc_emisor = models.CharField(max_length=255, blank=True)
    oidc_sujeto = models.CharField(max_length=255, blank=True)

    class Meta(AbstractUser.Meta):
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(
                fields=["oidc_emisor", "oidc_sujeto"], condition=~Q(oidc_sujeto=""), name="usuario_oidc_unico"
            )
        ]
