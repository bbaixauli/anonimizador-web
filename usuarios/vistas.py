"""Página de acceso y acceso con OpenID Connect."""

import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar

from . import oidc
from .formularios import FormularioAcceso

log = logging.getLogger(__name__)

MENSAJES = {
    "sin_permiso": FormularioAcceso.error_messages["sin_permiso"],
    "no_disponible": _("Ahora mismo no se puede comprobar tu cuenta. Inténtalo de nuevo en unos minutos."),
}
MENSAJE_GENERAL = _(
    "No se ha podido completar el acceso con la cuenta de la organización. Vuelve a intentarlo."
)


def con_formulario() -> bool:
    """Usuario y contraseña: con el directorio o la cuenta de emergencia."""
    return any(b != "usuarios.oidc.AccesoOIDC" for b in settings.AUTHENTICATION_BACKENDS)


class Acceso(LoginView):
    template_name = "usuarios/acceso.html"
    authentication_form = FormularioAcceso
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            con_formulario=con_formulario() or not settings.OIDC_EMISOR,
            con_oidc=bool(settings.OIDC_EMISOR),
            **kwargs,
        )


def _vuelta(request) -> str:
    base = settings.URL_PUBLICA or request.build_absolute_uri("/").rstrip("/")
    return base + reverse("acceso_oidc_vuelta")


def _siguiente(request, valor: str) -> str:
    seguro = url_has_allowed_host_and_scheme(valor, {request.get_host()}, require_https=request.is_secure())
    return valor if valor and seguro else ""


@login_not_required
@require_GET
def entrar_oidc(request):
    if not settings.OIDC_EMISOR:
        return redirect("acceso")
    try:
        return redirect(
            oidc.iniciar(request, _vuelta(request), _siguiente(request, request.GET.get("next", "")))
        )
    except oidc.ErrorOIDC as e:
        return _fallo(request, e)


@login_not_required
@require_GET
def vuelta_oidc(request):
    if not settings.OIDC_EMISOR:
        return redirect("acceso")
    reclamaciones = None
    try:
        reclamaciones, siguiente = oidc.completar(request, _vuelta(request))
        usuario = authenticate(request, oidc=reclamaciones)
    except oidc.ErrorOIDC as e:
        return _fallo(request, e, reclamaciones)
    if usuario is None:
        return _fallo(request, oidc.ErrorOIDC("rechazado"))
    request.canal_acceso = "oidc"
    login(request, usuario, backend="usuarios.oidc.AccesoOIDC")
    return redirect(_siguiente(request, siguiente) or settings.LOGIN_REDIRECT_URL)


def _fallo(request, e: oidc.ErrorOIDC, reclamaciones=None):
    if e.codigo == "no_disponible":
        log.error("el proveedor OpenID Connect no está disponible: %s", e.detalle)
    elif e.detalle:
        log.warning("acceso con OpenID Connect rechazado (%s): %s", e.codigo, e.detalle)
    usuario = ""
    if e.codigo == "sin_permiso" and reclamaciones:
        usuario = str(reclamaciones.get(settings.OIDC_RECLAMACION_USUARIO) or "").strip().lower()[:150]
    registrar(
        Operacion.ENTRAR,
        Resultado.ERROR if e.codigo == "no_disponible" else Resultado.RECHAZADO,
        request=request,
        usuario=usuario,
        motivo=e.codigo,
        canal="oidc",
    )
    messages.error(request, MENSAJES.get(e.codigo, MENSAJE_GENERAL))
    return redirect("acceso")
