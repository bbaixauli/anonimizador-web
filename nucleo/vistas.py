import hmac
import logging

import redis
from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.db import DatabaseError, connection
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from . import apariencia, estado

log = logging.getLogger(__name__)


@require_safe
def inicio(request):
    return render(request, "inicio.html")


@login_not_required
@require_safe
def tema(request):
    """Variables CSS de la apariencia. Con la versión vigente en la dirección, se conserva un año."""
    datos = apariencia.vigente()
    r = HttpResponse(datos["css"], content_type="text/css; charset=utf-8")
    if request.GET.get("v") == datos["version"]:
        r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        r.headers["Cache-Control"] = "no-cache"
    return r


# Una imagen se sirve como documento aislado: aunque se abra directamente, no puede ejecutar nada.
POLITICA_IMAGEN = "default-src 'none'; style-src 'unsafe-inline'; sandbox"


@login_not_required
@require_safe
def imagen(request, clave):
    """Logotipo o favicon de la apariencia. Con la versión vigente en la dirección, se conserva un año."""
    from parametros.models import Imagen

    if clave not in apariencia.IMAGENES or not (img := Imagen.objects.filter(clave=clave).first()):
        raise Http404
    r = HttpResponse(bytes(img.datos), content_type=img.tipo)
    r.headers["Content-Security-Policy"] = POLITICA_IMAGEN
    r.headers["X-Content-Type-Options"] = "nosniff"
    vigente = apariencia.vigente()["imagenes"].get(clave)
    r.headers["Cache-Control"] = (
        "public, max-age=31536000, immutable" if request.GET.get("v") == vigente else "no-cache"
    )
    return r


@login_not_required
@require_safe
def accesibilidad(request):
    return render(request, "accesibilidad.html")


@login_not_required
@require_safe
def ayuda(request):
    """Tareas frecuentes paso a paso y el canal de soporte. Sin sesión, para quien no consigue entrar."""
    return render(request, "ayuda.html")


@login_not_required
@never_cache
@require_safe
def salud(request):
    """Estado de la aplicación y de los servicios que necesita. No es público el motivo del fallo."""
    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
        with redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2, socket_connect_timeout=2) as r:
            r.ping()
    except (DatabaseError, redis.RedisError) as e:
        log.error("servicio no disponible: %s", type(e).__name__)
        return JsonResponse({"estado": "error"}, status=503)
    return JsonResponse({"estado": "correcto"})


def _supervision(request) -> None:
    """Las comprobaciones detalladas y las métricas solo responden con el token de supervisión."""
    esperado = settings.TOKEN_SUPERVISION
    if not esperado:
        raise Http404
    dado = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(dado.encode(), esperado.encode()):
        raise Http404


@login_not_required
@never_cache
@require_safe
def servicios(request):
    """Cada servicio que necesita la aplicación. 503 si alguno falla."""
    _supervision(request)
    componentes = estado.componentes()
    bien = all(componentes.values())
    return JsonResponse(
        {"estado": "correcto" if bien else "error", "componentes": componentes}, status=200 if bien else 503
    )


@login_not_required
@never_cache
@require_safe
def metricas(request):
    _supervision(request)
    return HttpResponse(estado.metricas(), content_type="text/plain; version=0.0.4; charset=utf-8")
