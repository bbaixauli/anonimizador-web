from datetime import datetime, time

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from auditoria.models import Operacion
from auditoria.registro import registrar
from catalogo.infotipos import disponibles
from catalogo.models import ListaExcepciones
from nucleo.tablas import Columna, Tabla
from parametros.valores import leer
from trabajos.asistentes import privado_de
from trabajos.formularios import ConfiguracionLote, FormaDeOcultar
from trabajos.vistas import usuario

from .formularios import NuevoToken
from .models import Token
from .openapi import especificacion
from .v1 import MENSAJES


def _activa():
    if not leer("api").activa:
        raise Http404


@usuario
@require_safe
def tokens(request):
    listado = Tabla(
        request,
        Token.objects.de(request.user),
        [
            Columna(_("Nombre"), "nombre"),
            Columna(_("Empieza por")),
            Columna(_("Estado"), "caduca"),
            Columna(_("Último uso"), "usado"),
            Columna(_("Acciones")),
        ],
        "-creado",
    )
    return render(
        request,
        "api/tokens.html",
        {
            "tokens": listado.pagina,
            "tabla": listado,
            "activa": leer("api").activa,
            # Sin directorio en el que comprobarla, la cuenta debe entrar de vez en cuando.
            "renovacion": leer("api").renovacion if request.user.oidc_sujeto else None,
        },
    )


def _formularios(request, datos=None):
    listas = [
        (str(x.pk), f"{x.nombre} ({_('global')})" if x.propietario_id is None else x.nombre)
        for x in ListaExcepciones.objects.visibles(request.user)
    ]
    return (
        NuevoToken(datos, usuario=request.user),
        FormaDeOcultar(datos, prefix="modo"),
        ConfiguracionLote(
            datos,
            prefix="datos",
            disponibles=disponibles(request.user),
            listas=listas,
            obligatorio=leer("proceso").modo_seguro == "obligatorio",
        ),
    )


@usuario
@require_http_methods(["GET", "HEAD", "POST"])
def nuevo(request):
    _activa()
    token, modo, datos = _formularios(request, request.POST or None)
    if request.method == "POST" and all(f.is_valid() for f in (token, modo, datos)):
        d = datos.cleaned_data
        configuracion = modo.cleaned_data["modo"] | {
            "salida": {k: d[k] for k in ("modo_seguro", "capa_texto", "conservar_codigos")},
            "coherente": d.get("coherente", True),
        }
        t = token.cleaned_data
        caduca = datetime.combine(t["caduca"], time.max, timezone.get_current_timezone())
        creado, valor = Token.crear(
            request.user,
            privado_de(request.user, d),
            nombre=t["nombre"],
            caduca=caduca,
            direcciones=t["direcciones"],
            documentos_dia=t["documentos_dia"],
            documentos_mes=t["documentos_mes"],
            configuracion=configuracion,
        )
        registrar(Operacion.CREAR_TOKEN, request=request, token=str(creado.pk))
        # Se muestra en la respuesta, no en una redirección: no queda en ninguna URL ni en el historial.
        return render(request, "api/creado.html", {"token": creado, "valor": valor})
    return render(request, "api/nuevo.html", {"formularios": (token, modo, datos)})


@usuario
@require_http_methods(["GET", "HEAD", "POST"])
def revocar(request, pk):
    t = get_object_or_404(Token.objects.de(request.user), pk=pk, revocado__isnull=True)
    if request.method != "POST":
        return render(request, "api/revocar.html", {"token": t})
    Token.objects.filter(pk=t.pk).update(revocado=timezone.now())
    registrar(Operacion.REVOCAR_TOKEN, request=request, token=str(t.pk))
    messages.success(request, _("El token se ha revocado: deja de funcionar ahora mismo."))
    return redirect("tokens")


@usuario
@require_safe
def documentacion(request):
    return render(
        request,
        "api/documentacion.html",
        {"activa": leer("api").activa, "mensajes": sorted(MENSAJES.items())},
    )


@login_not_required
@require_safe
def openapi(request):
    return JsonResponse(
        especificacion(request.build_absolute_uri("/api/v1/")), json_dumps_params={"ensure_ascii": False}
    )
