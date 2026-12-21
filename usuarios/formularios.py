import logging

from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from redis import RedisError

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from nucleo.peticiones import direccion

from .intentos import DemasiadosIntentos, Intento
from .ldap import ServicioNoDisponible, SinPermiso, motivo
from .models import Usuario
from .oidc import exige_segundo_factor

log = logging.getLogger(__name__)


class FormularioAcceso(AuthenticationForm):
    error_messages = {  # noqa: RUF012
        "invalid_login": _("El usuario o la contraseña no son correctos."),
        "inactive": _("Tu cuenta está desactivada. Contacta con el servicio de soporte."),
        "sin_permiso": _(
            "Tu cuenta no tiene permiso para usar esta aplicación. Solicítalo al servicio de soporte."
        ),
        "no_disponible": _(
            "Ahora mismo no se puede comprobar tu cuenta. Inténtalo de nuevo en unos minutos."
        ),
        "intentos": _("Demasiados intentos. Espera %(minutos)s minutos antes de volver a probar."),
        "segundo_factor": _(
            "Tu cuenta debe entrar con segundo factor: usa «Entrar con la cuenta de la organización»."
        ),
    }

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        # La cuenta de emergencia (con contraseña propia) queda fuera: es para cuando falla todo lo demás.
        if not user.has_usable_password() and exige_segundo_factor(user):
            raise self._error("segundo_factor")

    def clean(self):
        try:
            return self._comprobar()
        except ValidationError as e:
            nombre = self.cleaned_data.get("username", "")
            # Es fácil escribir la contraseña en el campo del usuario: solo se anotan cuentas conocidas.
            conocido = e.code == "sin_permiso" or Usuario.objects.filter(username__iexact=nombre).exists()
            registrar(
                Operacion.ENTRAR,
                Resultado.ERROR if e.code == "no_disponible" else Resultado.RECHAZADO,
                request=self.request,
                usuario=nombre.lower() if conocido else "",
                motivo=e.code,
            )
            raise

    def _comprobar(self):
        usuario, clave = self.cleaned_data.get("username"), self.cleaned_data.get("password")
        if not usuario or not clave:
            return self.cleaned_data
        if not settings.AUTHENTICATION_BACKENDS:
            log.error("no hay ninguna forma de acceso con contraseña: falta LDAP_SERVIDOR")
            raise self._error("no_disponible")
        try:
            intento = Intento(usuario, direccion(self.request))
            try:
                datos = super().clean()
            except ValidationError as e:
                if e.code == "segundo_factor":  # la contraseña era correcta
                    intento.correcto()
                raise
            except SinPermiso:
                intento.correcto()
                raise self._error("sin_permiso") from None
            except ServicioNoDisponible as e:
                intento.anular()
                log.error("el directorio no está disponible: %s", motivo(e.__cause__))
                raise self._error("no_disponible") from None
            intento.correcto()
            return datos
        except DemasiadosIntentos as e:
            log.warning("acceso rechazado por exceso de intentos")
            raise self._error("intentos", minutos=e.minutos) from None
        except RedisError as e:
            log.error("no se pueden contar los intentos de acceso: %s", type(e).__name__)
            raise self._error("no_disponible") from None

    def _error(self, codigo: str, **datos) -> ValidationError:
        return ValidationError(self.error_messages[codigo], code=codigo, params=datos)
