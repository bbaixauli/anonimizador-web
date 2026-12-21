"""Cierre de la sesión por inactividad o por superar la duración máxima."""

import time

from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.http import HttpResponse

from parametros.valores import leer

from .oidc import cerrada_por_el_proveedor

INICIO, ACTIVIDAD = "inicio_sesion", "ultima_actividad"


@receiver(user_logged_in)
def _anotar_inicio(sender, request, **kwargs):
    request.session[INICIO] = request.session[ACTIVIDAD] = time.time()


class CaducidadSesion:
    """La duración máxima obliga a volver a entrar: así una baja en el directorio acaba cerrando la sesión. Con
    OpenID Connect, además, el proveedor puede avisar de que la sesión se ha cerrado allí (`oidc.cierre_del_proveedor`)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            p, ahora = leer("seguridad"), time.time()
            inicio, actividad = (request.session.get(k, 0) for k in (INICIO, ACTIVIDAD))
            if ahora - inicio > p.duracion * 3600 or ahora - actividad > p.inactividad * 60:
                logout(request)
            elif request.user.oidc_sujeto and cerrada_por_el_proveedor(request.user, inicio):
                request.motivo_salida = "cierre_en_el_proveedor"
                logout(request)
            # Las consultas automáticas del estado de un trabajo no son actividad. Se evita además guardar la
            # sesión en cada petición.
            elif ahora - actividad > 30 and "X-Sondeo" not in request.headers:
                request.session[ACTIVIDAD] = ahora
        respuesta = self.get_response(request)
        if (
            "HX-Request" in request.headers
            and respuesta.status_code == 302
            and not request.user.is_authenticated
        ):
            # Sin sesión, se recarga la página entera para mostrar el acceso.
            return HttpResponse(headers={"HX-Refresh": "true"})
        return respuesta
