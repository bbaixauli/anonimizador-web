"""Qué está configurado en el entorno del servidor (`.env`), para quien administra la aplicación sin acceso a él.

Solo se muestra si cada servicio está configurado y si su conexión va cifrada: nunca direcciones, cuentas ni
claves. Los avisos señalan combinaciones que no funcionan o que conviene revisar.
"""

import os
import re
from dataclasses import dataclass

from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext as _

from .valores import leer


@dataclass
class Servicio:
    nombre: str
    configurado: bool
    estado: str
    seccion: str = ""  # sección de «Configuración» donde se prueba, si la hay

    @property
    def prueba(self) -> str:
        return reverse("configuracion", args=[self.seccion]) if self.seccion else ""


@dataclass
class Aviso:
    nivel: str  # error, warning o info, como los mensajes
    texto: str


NO = ""


def _cifrado(url: str) -> str:
    return _("Conexión cifrada") if url.startswith("https://") else _("Conexión SIN cifrar")


def _ldap_cifrado() -> bool:
    url = getattr(settings, "AUTH_LDAP_SERVER_URI", "")
    return url.startswith("ldaps://") or bool(getattr(settings, "AUTH_LDAP_START_TLS", False))


def bytes_de(tamano: str) -> int | None:
    """Tamaño en la sintaxis de nginx (5g, 500m, 1024k, 1000) en bytes; None si no se entiende o es 0 (sin
    límite)."""
    m = re.fullmatch(r"(\d+)([kmg]?)", tamano.strip().lower())
    if not m or not int(m.group(1)):
        return None
    return int(m.group(1)) * 1024 ** " kmg".index(m.group(2) or " ")


def servicios() -> list[Servicio]:
    ldap = getattr(settings, "AUTH_LDAP_SERVER_URI", "")
    correo = settings.EMAIL_HOST
    return [
        Servicio(
            _("Directorio LDAP"),
            bool(ldap),
            (_("Conexión cifrada") if _ldap_cifrado() else _("Conexión SIN cifrar")) if ldap else NO,
            "seguridad",
        ),
        Servicio(
            _("Proveedor de identidad (OpenID Connect)"),
            bool(settings.OIDC_EMISOR),
            _cifrado(settings.OIDC_EMISOR) if settings.OIDC_EMISOR else NO,
            "seguridad",
        ),
        Servicio(
            _("Modelo de lenguaje (LiteLLM)"),
            bool(settings.LITELLM_BASE_URL),
            _cifrado(settings.LITELLM_BASE_URL) if settings.LITELLM_BASE_URL else NO,
            "modelo",
        ),
        Servicio(
            _("Correo para los avisos"),
            bool(correo),
            (
                _("Conexión cifrada")
                if settings.EMAIL_USE_SSL or settings.EMAIL_USE_TLS
                else _("Conexión SIN cifrar")
            )
            if correo
            else NO,
            "avisos",
        ),
        Servicio(_("Antivirus"), bool(settings.CLAMAV), NO, "documentos"),
        Servicio(
            _("Almacenamiento de objetos"),
            bool(settings.ALMACEN_S3_URL),
            _cifrado(settings.ALMACEN_S3_URL)
            if settings.ALMACEN_S3_URL
            else _("El contenido de los documentos se guarda en la base de datos"),
            "retencion",
        ),
        Servicio(_("Dirección pública"), bool(settings.URL_PUBLICA), settings.URL_PUBLICA),
        Servicio(_("Supervisión (/salud/servicios/ y /metricas/)"), bool(settings.TOKEN_SUPERVISION), NO),
        Servicio(
            _("Proxy de salida"),
            bool(os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")),
            NO,
        ),
        Servicio(_("Autoridad de certificación de la organización"), bool(settings.CERTIFICADO_CA), NO),
    ]


def capacidad() -> list[tuple[str, str]]:
    """Valores que la web puede ver. Los de los procesos de las tareas solo los conoce el servidor."""
    procesos = os.environ.get("GUNICORN_CMD_ARGS", "")
    return [
        (
            _("Segundos que se conserva cada conexión a la base de datos"),
            str(settings.DATABASES["default"]["CONN_MAX_AGE"]),
        ),
        (_("Procesos e hilos de la aplicación web"), procesos or _("Por defecto (3 × 8)")),
        (_("Tamaño máximo de una petición en el proxy"), settings.PETICION_MAXIMA),
        (
            _("Claves de cifrado anteriores, aún válidas para descifrar"),
            str(len(settings.CLAVES_CIFRADO) - 1),
        ),
    ]


def avisos() -> list[Aviso]:
    lista = []
    correo, documentos = leer("avisos"), leer("documentos")
    if not _ldap_cifrado() and getattr(settings, "AUTH_LDAP_SERVER_URI", ""):
        lista.append(
            Aviso(
                "error", _("Las contraseñas viajan sin cifrar hasta el directorio: usa ldaps:// o StartTLS.")
            )
        )
    if os.environ.get("ACCESO_LOCAL", "") == "1":
        lista.append(
            Aviso(
                "warning",
                _(
                    "La cuenta local de emergencia está permitida. Desactívala (ACCESO_LOCAL) en cuanto no haga falta."
                ),
            )
        )
    if correo.activos and not settings.EMAIL_HOST:
        lista.append(
            Aviso(
                "error",
                _(
                    "Los avisos por correo están activados, pero no hay servidor de correo: no se envía ninguno."
                ),
            )
        )
    if correo.activos and not settings.URL_PUBLICA:
        lista.append(
            Aviso(
                "warning",
                _("Los avisos por correo no enlazan al trabajo: falta la dirección pública (URL_PUBLICA)."),
            )
        )
    maxima = bytes_de(settings.PETICION_MAXIMA)
    lote = documentos.ficheros * documentos.tamano * 1024**2
    if maxima is not None and lote > maxima:
        lista.append(
            Aviso(
                "warning",
                _(
                    "Un lote completo puede ocupar hasta %(lote)s MB (%(n)s documentos de %(mb)s MB), pero el proxy "
                    "solo admite %(maxima)s: los lotes más grandes se rechazarán. Baja los límites de «Documentos» o "
                    "pide que se suba PETICION_MAXIMA."
                )
                % {
                    "lote": documentos.ficheros * documentos.tamano,
                    "n": documentos.ficheros,
                    "mb": documentos.tamano,
                    "maxima": settings.PETICION_MAXIMA,
                },
            )
        )
    for url, servicio in (
        (settings.LITELLM_BASE_URL, _("el modelo de lenguaje")),
        (settings.ALMACEN_S3_URL, _("el almacenamiento de objetos")),
    ):
        if url.startswith("http://"):
            lista.append(
                Aviso(
                    "info",
                    _(
                        "La conexión con %(servicio)s no está cifrada: solo es aceptable dentro de una red de confianza."
                    )
                    % {"servicio": servicio},
                )
            )
    if settings.NIVEL_LOGS == "DEBUG":
        lista.append(
            Aviso(
                "warning",
                _(
                    "Los logs están en nivel DEBUG, que incluye nombres de usuario: vuelve a INFO al terminar."
                ),
            )
        )
    if not settings.CLAMAV:
        lista.append(
            Aviso(
                "info", _("No hay antivirus: actívalo si los documentos llegan de fuera de la organización.")
            )
        )
    if not settings.TOKEN_SUPERVISION:
        lista.append(
            Aviso(
                "info",
                _("Sin token de supervisión, el estado y las métricas no se pueden vigilar desde fuera."),
            )
        )
    return lista
