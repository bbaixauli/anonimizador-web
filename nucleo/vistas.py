import logging

import redis
from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

log = logging.getLogger(__name__)


@require_safe
def inicio(request):
    return render(request, "inicio.html")


@login_not_required
@require_safe
def accesibilidad(request):
    return render(request, "accesibilidad.html")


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
