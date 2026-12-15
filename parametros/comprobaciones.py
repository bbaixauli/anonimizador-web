"""Pruebas de conexión con los servicios externos. Ningún mensaje incluye direcciones ni claves."""

import logging
import smtplib

import httpx
import ldap
from django.conf import settings
from django.core.mail import get_connection
from django.utils.translation import gettext as _

from motor import red
from usuarios.ldap import bases_inexistentes, motivo

from .valores import leer

log = logging.getLogger(__name__)


class Fallo(Exception):
    pass


def directorio() -> str:
    if not getattr(settings, "AUTH_LDAP_SERVER_URI", ""):
        raise Fallo(_("No está configurado: falta LDAP_SERVIDOR."))
    c = ldap.initialize(settings.AUTH_LDAP_SERVER_URI)
    try:
        for opcion, valor in settings.AUTH_LDAP_CONNECTION_OPTIONS.items():
            c.set_option(opcion, valor)
        if settings.AUTH_LDAP_START_TLS:
            c.start_tls_s()
        c.simple_bind_s(settings.AUTH_LDAP_BIND_DN, settings.AUTH_LDAP_BIND_PASSWORD)
        bases = bases_inexistentes(c)
        vacios = []
        for grupos in settings.AUTH_LDAP_GRUPOS_POR_ROL.values():
            for dn in grupos:
                try:
                    c.search_s(dn, ldap.SCOPE_BASE, attrlist=["cn"])
                except ldap.NO_SUCH_OBJECT:
                    vacios.append(dn)
    except ldap.INVALID_CREDENTIALS as e:
        raise Fallo(_("El directorio rechaza la cuenta de consulta.")) from e
    except ldap.LDAPError as e:
        raise Fallo(_("No hay conexión con el directorio (%(error)s).") % {"error": motivo(e)}) from e
    finally:
        c.unbind_s()
    if bases:
        raise Fallo("; ".join(bases) + ".")
    if vacios:
        raise Fallo(_("No existen estos grupos: %(grupos)s.") % {"grupos": "; ".join(sorted(vacios))})
    cifrado = settings.AUTH_LDAP_START_TLS or "ldap://" not in settings.AUTH_LDAP_SERVER_URI
    if not cifrado:
        return _("Hay conexión, pero NO está cifrada: las contraseñas viajan en claro por la red.")
    return _("Hay conexión cifrada y existen todos los grupos configurados.")


def modelo() -> str:
    if not settings.LITELLM_BASE_URL:
        raise Fallo(_("No está configurado: falta LITELLM_BASE_URL."))
    p = leer("modelo")
    try:
        with red.cliente(
            settings.CERTIFICADO_CA, headers=settings.LITELLM_CABECERAS, timeout=min(p.espera, 20)
        ) as c:
            r = c.get(f"{settings.LITELLM_BASE_URL}/models")
            r.raise_for_status()
            disponibles = {m["id"] for m in r.json()["data"]}
    except httpx.HTTPStatusError as e:
        raise Fallo(
            _("LiteLLM responde con el error %(codigo)s.") % {"codigo": e.response.status_code}
        ) from e
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError) as e:
        raise Fallo(_("No hay conexión con LiteLLM (%(error)s).") % {"error": red.causa(e)}) from e
    if not p.deteccion:
        raise Fallo(_("Hay conexión, pero falta elegir el modelo de detección."))
    if ausentes := {m for m in (p.deteccion, p.vision) if m} - disponibles:
        raise Fallo(
            _("LiteLLM no ofrece estos modelos: %(modelos)s.") % {"modelos": ", ".join(sorted(ausentes))}
        )
    return _("Hay conexión y los modelos configurados están disponibles.")


PRUEBA_VISION = "Expediente 4831 de prueba"


def _imagen_de_prueba() -> str:
    import base64

    import pymupdf

    doc = pymupdf.open()
    p = doc.new_page(width=400, height=80)
    p.insert_text((20, 50), PRUEBA_VISION, fontsize=20)
    return "data:image/png;base64," + base64.b64encode(p.get_pixmap(dpi=150).tobytes("png")).decode()


def _admite_imagenes(c: httpx.Client, nombre: str) -> bool | None:
    """Lo que dice LiteLLM del modelo, si lo sabe."""
    try:
        r = c.get(f"{settings.LITELLM_BASE_URL}/model/info")
        r.raise_for_status()
        for m in r.json().get("data", []):
            if m.get("model_name") == nombre:
                return (m.get("model_info") or {}).get("supports_vision")
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        pass
    return None


def vision() -> str:
    """Envía una imagen con un texto conocido y comprueba que el modelo lo transcribe."""
    from motor.llm import ErrorLLM, Modelo, Uso
    from motor.vision import normalizar, transcribir

    if not settings.LITELLM_BASE_URL:
        raise Fallo(_("No está configurado: falta LITELLM_BASE_URL."))
    p = leer("modelo")
    if not p.vision:
        raise Fallo(
            _("Falta elegir el modelo con visión en «Modelo de lenguaje». Sin él se usa solo Tesseract.")
        )
    uso = Uso()
    with red.cliente(
        settings.CERTIFICADO_CA, headers=settings.LITELLM_CABECERAS, timeout=min(p.espera, 60)
    ) as c:
        if _admite_imagenes(c, p.vision) is False:
            raise Fallo(_("Según LiteLLM, el modelo %(modelo)s no admite imágenes.") % {"modelo": p.vision})
        c.base_url = f"{settings.LITELLM_BASE_URL}/"
        try:
            lineas = transcribir(Modelo(c, p.vision, intentos=1), _imagen_de_prueba(), uso)
        except ErrorLLM as e:
            raise Fallo(
                _("El modelo no ha transcrito la imagen de prueba (%(error)s).") % {"error": str(e)[:80]}
            ) from e
    if normalizar(PRUEBA_VISION) not in normalizar(" ".join(lineas)):
        raise Fallo(
            _("El modelo responde, pero no ha leído bien la imagen de prueba: puede que no admita imágenes.")
        )
    return _("El modelo lee imágenes: ha transcrito la prueba en %(s).1f s.") % {"s": sum(uso.latencias)}


def correo() -> str:
    if not settings.EMAIL_HOST:
        raise Fallo(_("No está configurado: falta SMTP_SERVIDOR."))
    try:
        c = get_connection()
        c.open()
        c.close()
    except (OSError, smtplib.SMTPException) as e:
        raise Fallo(
            _("No hay conexión con el servidor de correo (%(error)s).") % {"error": type(e).__name__}
        ) from e
    return _("Hay conexión con el servidor de correo.")


COMPROBACIONES = {"directorio": directorio, "modelo": modelo, "vision": vision, "correo": correo}


def comprobar(nombre: str) -> tuple[bool, str]:
    try:
        return True, COMPROBACIONES[nombre]()
    except Fallo as e:
        log.warning("falla la conexión con %s: %s", nombre, type(e.__cause__).__name__)
        return False, str(e)
