"""Cierre de la sesión por inactividad o por superar la duración máxima."""

import time

from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from parametros.valores import leer

INICIO, ACTIVIDAD = "inicio_sesion", "ultima_actividad"


@receiver(user_logged_in)
def _anotar_inicio(sender, request, **kwargs):
    request.session[INICIO] = request.session[ACTIVIDAD] = time.time()


class CaducidadSesion:
    """La duración máxima obliga a volver a entrar: así una baja en el directorio acaba cerrando la sesión."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            p, ahora = leer("seguridad"), time.time()
            inicio, actividad = (request.session.get(k, 0) for k in (INICIO, ACTIVIDAD))
            if ahora - inicio > p.duracion * 3600 or ahora - actividad > p.inactividad * 60:
                logout(request)
            elif ahora - actividad > 30:  # evita guardar la sesión en cada petición
                request.session[ACTIVIDAD] = ahora
        return self.get_response(request)
