from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from .models import Operacion
from .registro import registrar


@receiver(user_logged_in)
def _entrar(sender, request, user, **kwargs):
    registrar(Operacion.ENTRAR, request=request, usuario=user.username)


@receiver(user_logged_out)
def _salir(sender, request, user, **kwargs):
    if user:
        registrar(Operacion.SALIR, request=request, usuario=user.username)
