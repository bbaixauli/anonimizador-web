from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from .models import Operacion
from .registro import registrar


@receiver(user_logged_in)
def _entrar(sender, request, user, **kwargs):
    canal = getattr(request, "canal_acceso", None)  # «oidc» si entra con el proveedor de identidad
    registrar(Operacion.ENTRAR, request=request, usuario=user.username, **({"canal": canal} if canal else {}))


@receiver(user_logged_out)
def _salir(sender, request, user, **kwargs):
    if user:
        motivo = getattr(request, "motivo_salida", None)  # p. ej., cerrada desde el proveedor de identidad
        registrar(
            Operacion.SALIR, request=request, usuario=user.username, **({"motivo": motivo} if motivo else {})
        )
