"""Avisos de trabajos terminados: en la aplicación y, si está activado, por correo.

El correo no lleva nombres de fichero, datos personales ni adjuntos: solo el tipo de trabajo, la fecha, cómo ha
terminado y un enlace a la aplicación.
"""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from parametros.valores import leer

from .models import Trabajo

log = logging.getLogger(__name__)


def resultado(trabajo: Trabajo) -> str:
    """Cómo ha terminado, en una frase que distingue éxito, éxito parcial y error."""
    return {
        Trabajo.Estado.TERMINADO: _("ha terminado correctamente"),
        Trabajo.Estado.PARCIAL: _("ha terminado, pero algún documento no se ha podido procesar"),
        Trabajo.Estado.FALLIDO: _("no se ha podido procesar"),
        Trabajo.Estado.RECHAZADO: _(
            "no se ha procesado porque algún fichero no se admite o se supera un límite"
        ),
        Trabajo.Estado.REVISION: _("está esperando a que revises lo detectado"),
    }.get(trabajo.estado, "")


def sin_ver(usuario):
    return Trabajo.objects.de(usuario).filter(estado__in=Trabajo.AVISAN, visto=False).order_by("-terminado")


def contexto(request) -> dict:
    """Número de trabajos terminados que su propietario aún no ha consultado, para el menú."""
    usuario = getattr(request, "user", None)
    if not usuario or not usuario.is_authenticated or not usuario.has_perm("usuarios.crear_trabajos"):
        return {}
    return {"trabajos_sin_ver": sin_ver(usuario).count()}


def por_correo(trabajo: Trabajo) -> None:
    configuracion, destino = leer("avisos"), trabajo.propietario.email
    if not configuracion.activos or not configuracion.remitente or not destino:
        return
    creado = date_format(timezone.localtime(trabajo.creado), "j \\d\\e F, H:i")
    frase = resultado(trabajo)
    asunto = _("Anonimizador: tu trabajo %(resultado)s") % {"resultado": frase}
    lineas = [
        _("Tu trabajo de tipo «%(tipo)s» del %(fecha)s %(resultado)s.")
        % {"tipo": trabajo.get_tipo_display(), "fecha": creado, "resultado": frase},
        "",
    ]
    if settings.URL_PUBLICA:
        lineas.append(
            _("Consulta el resultado en %(url)s")
            % {"url": settings.URL_PUBLICA + reverse("trabajo", args=[trabajo.pk])}
        )
    else:
        lineas.append(_("Consulta el resultado en «Mis trabajos», en la aplicación."))
    if trabajo.caduca:
        lineas.append(
            _("El resultado se borrará el %(fecha)s.")
            % {"fecha": date_format(timezone.localtime(trabajo.caduca), "j \\d\\e F, H:i")}
        )
    try:
        send_mail(asunto, "\n".join(lineas), configuracion.remitente, [destino])
    except OSError as e:  # también los errores de SMTP; el aviso no debe afectar al trabajo
        log.warning("no se puede enviar el aviso del trabajo %s: %s", trabajo.pk, type(e).__name__)
