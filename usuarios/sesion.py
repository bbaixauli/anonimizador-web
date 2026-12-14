"""Duración máxima de la sesión, además de la caducidad por inactividad."""

import time

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

CLAVE = "inicio_sesion"


@receiver(user_logged_in)
def _anotar_inicio(sender, request, **kwargs):
    request.session[CLAVE] = time.time()


class DuracionMaxima:
    """Obliga a volver a entrar, de modo que una baja en el directorio no mantenga la sesión indefinidamente."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            inicio = request.session.get(CLAVE, 0)
            if time.time() - inicio > settings.DURACION_MAXIMA_SESION:
                logout(request)
        return self.get_response(request)
