"""Acceso con OpenID Connect: el proveedor de identidad de la organización (Keycloak, AD FS, Entra ID…) comprueba
la cuenta y dice a qué grupos pertenece. La aplicación no ve la contraseña.

Flujo «authorization code» con PKCE y cliente confidencial. Del token de identidad se comprueban la firma (con
las claves publicadas por el proveedor), el emisor, la audiencia, la caducidad y el `nonce`.
"""

import base64
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from django.conf import settings
from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.db import transaction
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from motor import red

from .models import Usuario
from .permisos import PermisosPorRol
from .roles import DAN_ACCESO, Rol

log = logging.getLogger(__name__)

SESION = "oidc"
VIGENCIA_DESCUBRIMIENTO = 3600  # segundos que se guarda la configuración del proveedor
MARGEN = 60  # segundos de diferencia admitida entre los relojes
# Solo firmas asimétricas: con HMAC, cualquiera que conozca la clave pública podría firmar.
ALGORITMOS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]


class ErrorOIDC(Exception):
    """El acceso no se ha completado. `codigo`: motivo para la auditoría y el mensaje."""

    def __init__(self, codigo: str, detalle: str = ""):
        super().__init__(codigo)
        self.codigo, self.detalle = codigo, detalle


class SinPermiso(ErrorOIDC):
    def __init__(self):
        super().__init__("sin_permiso")


def _cliente() -> httpx.Client:
    return red.cliente(settings.CERTIFICADO_CA, timeout=httpx.Timeout(10))


def _pedir(metodo: str, url: str, **opciones) -> dict:
    try:
        with _cliente() as c:
            r = c.request(metodo, url, **opciones)
    except httpx.HTTPError as e:
        raise ErrorOIDC("no_disponible", red.causa(e)) from e
    if r.status_code >= 400:
        # Sin el cuerpo: puede repetir el código de autorización.
        raise ErrorOIDC(
            "no_disponible" if r.status_code >= 500 else "rechazado", f"{url}: HTTP {r.status_code}"
        )
    try:
        return r.json()
    except ValueError as e:
        raise ErrorOIDC("no_disponible", f"{url}: la respuesta no es JSON") from e


def configuracion() -> dict:
    """La configuración publicada por el proveedor (`/.well-known/openid-configuration`)."""
    clave = f"oidc:configuracion:{settings.OIDC_EMISOR}"
    if datos := cache.get(clave):
        return datos
    datos = _pedir("GET", f"{settings.OIDC_EMISOR}/.well-known/openid-configuration")
    if datos.get("issuer", "").rstrip("/") != settings.OIDC_EMISOR:
        raise ErrorOIDC(
            "no_disponible", f"el proveedor se identifica como «{datos.get('issuer')}», no OIDC_EMISOR"
        )
    faltan = {"authorization_endpoint", "token_endpoint", "jwks_uri"} - datos.keys()
    if faltan:
        raise ErrorOIDC(
            "no_disponible", f"faltan en la configuración del proveedor: {', '.join(sorted(faltan))}"
        )
    cache.set(clave, datos, VIGENCIA_DESCUBRIMIENTO)
    return datos


def _claves(renovar: bool = False) -> KeySet:
    clave = f"oidc:claves:{settings.OIDC_EMISOR}"
    datos = None if renovar else cache.get(clave)
    if datos is None:
        datos = _pedir("GET", configuracion()["jwks_uri"])
        cache.set(clave, datos, VIGENCIA_DESCUBRIMIENTO)
    return KeySet.import_key_set(datos)


def _aleatorio() -> str:
    return secrets.token_urlsafe(32)


def iniciar(request, vuelta: str, siguiente: str, segundo_factor: bool = False) -> str:
    """Guarda en la sesión lo necesario para comprobar la vuelta y devuelve la dirección del proveedor. Con
    `segundo_factor`, le pide que lo use (acr_values)."""
    estado, nonce, verificador = _aleatorio(), _aleatorio(), _aleatorio()
    request.session[SESION] = {
        "estado": estado,
        "nonce": nonce,
        "verificador": verificador,
        "siguiente": siguiente,
        "segundo_factor": segundo_factor,
    }
    reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
    parametros = {
        "response_type": "code",
        "client_id": settings.OIDC_CLIENTE,
        "redirect_uri": vuelta,
        "scope": " ".join(dict.fromkeys(settings.OIDC_AMBITOS)),
        "state": estado,
        "nonce": nonce,
        "code_challenge": reto,
        "code_challenge_method": "S256",
    }
    if segundo_factor:
        parametros["acr_values"] = settings.OIDC_ACR_SEGUNDO_FACTOR
    return f"{configuracion()['authorization_endpoint']}?{urlencode(parametros)}"


@dataclass
class Vuelta:
    reclamaciones: dict
    siguiente: str
    token: str  # el de identidad, para cerrar después la sesión en el proveedor
    segundo_factor_pedido: bool

    @property
    def con_segundo_factor(self) -> bool:
        acr = settings.OIDC_ACR_SEGUNDO_FACTOR
        return bool(acr) and secrets.compare_digest(str(self.reclamaciones.get("acr", "")), acr)


def exige_segundo_factor(usuario) -> bool:
    """Lo que dice «Configuración → Seguridad» para esta cuenta, según sus roles."""
    from parametros.valores import leer

    if not settings.OIDC_ACR_SEGUNDO_FACTOR:
        return False
    politica = leer("seguridad").segundo_factor
    if politica == "todos":
        return True
    if politica == "gestion":
        return usuario.groups.filter(name__in=[Rol.ADMINISTRADOR, Rol.AUDITOR]).exists()
    return False


def completar(request, vuelta: str) -> Vuelta:
    """Comprueba la vuelta del proveedor y devuelve las reclamaciones de la cuenta y lo demás que hace falta."""
    guardado = request.session.pop(SESION, None)
    if not guardado or not secrets.compare_digest(request.GET.get("state", ""), guardado["estado"]):
        raise ErrorOIDC("estado_no_valido")
    if error := request.GET.get("error"):
        # access_denied, login_required…: el proveedor no ha dejado entrar.
        raise ErrorOIDC("rechazado", error[:80])
    if not (codigo := request.GET.get("code")):
        raise ErrorOIDC("estado_no_valido")
    conf = configuracion()
    tokens = _pedir(
        "POST",
        conf["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "code": codigo,
            "redirect_uri": vuelta,
            "code_verifier": guardado["verificador"],
        },
        auth=(settings.OIDC_CLIENTE, settings.OIDC_SECRETO),
    )
    if not tokens.get("id_token"):
        raise ErrorOIDC("rechazado", "el proveedor no devuelve el token de identidad")
    reclamaciones = _validar(tokens["id_token"], guardado["nonce"])
    # Algunos proveedores solo dan los grupos en userinfo.
    if settings.OIDC_RECLAMACION_GRUPOS not in reclamaciones and conf.get("userinfo_endpoint"):
        info = _pedir(
            "GET",
            conf["userinfo_endpoint"],
            headers={"Authorization": f"Bearer {tokens.get('access_token', '')}"},
        )
        if info.get("sub") == reclamaciones["sub"]:
            reclamaciones = info | reclamaciones
    return Vuelta(
        reclamaciones,
        guardado.get("siguiente", ""),
        tokens["id_token"],
        guardado.get("segundo_factor", False),
    )


def _validar(token: str, nonce: str) -> dict:
    try:
        try:
            datos = jwt.decode(token, _claves(), algorithms=ALGORITMOS)
        except (JoseError, ValueError):
            datos = jwt.decode(
                token, _claves(renovar=True), algorithms=ALGORITMOS
            )  # el proveedor ha cambiado de clave
    except (JoseError, ValueError) as e:
        raise ErrorOIDC("token_no_valido", type(e).__name__) from e
    r = datos.claims
    ahora = time.time()
    audiencia = r.get("aud")
    audiencias = audiencia if isinstance(audiencia, list) else [audiencia]
    if str(r.get("iss", "")).rstrip("/") != settings.OIDC_EMISOR:
        raise ErrorOIDC("token_no_valido", "emisor")
    if settings.OIDC_CLIENTE not in audiencias or (
        len(audiencias) > 1 and r.get("azp") != settings.OIDC_CLIENTE
    ):
        raise ErrorOIDC("token_no_valido", "audiencia")
    if not isinstance(r.get("exp"), int | float) or r["exp"] < ahora - MARGEN:
        raise ErrorOIDC("token_no_valido", "caducado")
    if isinstance(r.get("iat"), int | float) and r["iat"] > ahora + MARGEN:
        raise ErrorOIDC("token_no_valido", "emitido en el futuro")
    if not secrets.compare_digest(str(r.get("nonce", "")), nonce):
        raise ErrorOIDC("token_no_valido", "nonce")
    if not r.get("sub"):
        raise ErrorOIDC("token_no_valido", "sin sub")
    return r


def salida(token: str, vuelta: str) -> str:
    """Dirección del proveedor que cierra allí la sesión y vuelve a `vuelta`, o "" si no lo permite."""
    fin = configuracion().get("end_session_endpoint")
    if not fin:
        return ""
    datos = {"id_token_hint": token, "client_id": settings.OIDC_CLIENTE, "post_logout_redirect_uri": vuelta}
    return f"{fin}{'&' if '?' in fin else '?'}{urlencode(datos)}"


EVENTO_CIERRE = "http://schemas.openid.net/event/backchannel-logout"


def cierre_del_proveedor(token: str) -> Usuario | None:
    """Comprueba un aviso de cierre de sesión del proveedor («back-channel logout») y devuelve la cuenta cuyas
    sesiones hay que cerrar. Lanza ErrorOIDC si no es válido."""
    try:
        try:
            datos = jwt.decode(token, _claves(), algorithms=ALGORITMOS)
        except (JoseError, ValueError):
            datos = jwt.decode(token, _claves(renovar=True), algorithms=ALGORITMOS)
    except (JoseError, ValueError) as e:
        raise ErrorOIDC("token_no_valido", type(e).__name__) from e
    r = datos.claims
    audiencia = r.get("aud")
    if str(r.get("iss", "")).rstrip("/") != settings.OIDC_EMISOR:
        raise ErrorOIDC("token_no_valido", "emisor")
    if settings.OIDC_CLIENTE not in (audiencia if isinstance(audiencia, list) else [audiencia]):
        raise ErrorOIDC("token_no_valido", "audiencia")
    if not isinstance(r.get("iat"), int | float) or abs(time.time() - r["iat"]) > 300:
        raise ErrorOIDC("token_no_valido", "iat")
    if EVENTO_CIERRE not in (r.get("events") or {}) or "nonce" in r:
        raise ErrorOIDC("token_no_valido", "no es un aviso de cierre")
    if not r.get("sub"):
        raise ErrorOIDC("token_no_valido", "sin sub")  # solo con sid no se sabe de quién es
    return Usuario.objects.filter(oidc_emisor=settings.OIDC_EMISOR, oidc_sujeto=str(r["sub"])).first()


def _clave_cierre(usuario) -> str:
    return f"oidc:cierre:{usuario.pk}"


def cerrar_sesiones(usuario) -> None:
    """Las sesiones de la cuenta empezadas hasta ahora dejan de valer (`usuarios.sesion` las cierra)."""
    from parametros.valores import leer

    # Basta con recordarlo mientras pueda durar una sesión.
    cache.set(_clave_cierre(usuario), time.time(), int(leer("seguridad").duracion) * 3600 + 60)


def cerrada_por_el_proveedor(usuario, inicio: float) -> bool:
    cierre = cache.get(_clave_cierre(usuario))
    return cierre is not None and inicio <= cierre


def por_renovar(usuario) -> bool:
    """Una cuenta del proveedor no se puede comprobar fuera de la entrada: sus tokens de la API solo funcionan si
    ha entrado en los últimos días configurados («Configuración → API»)."""
    from django.utils import timezone

    from parametros.valores import leer

    limite = timezone.now() - timezone.timedelta(days=int(leer("api").renovacion))
    return usuario.last_login is None or usuario.last_login < limite


def roles(reclamaciones: dict) -> list[Rol]:
    grupos = reclamaciones.get(settings.OIDC_RECLAMACION_GRUPOS) or []
    if isinstance(grupos, str):
        grupos = [grupos]
    suyos = {str(g).strip().casefold() for g in grupos}
    return [rol for rol, valores in settings.OIDC_GRUPOS_POR_ROL.items() if valores & suyos]


class AccesoOIDC(PermisosPorRol, BaseBackend):
    """Crea o actualiza la cuenta con las reclamaciones ya comprobadas por `completar`."""

    def authenticate(self, request, oidc=None):
        if oidc is None:
            return None
        suyos = roles(oidc)
        if not DAN_ACCESO.intersection(suyos):
            raise SinPermiso
        nombre = str(oidc.get(settings.OIDC_RECLAMACION_USUARIO) or "").strip().lower()
        if not nombre or len(nombre) > 150:
            raise ErrorOIDC("token_no_valido", f"sin {settings.OIDC_RECLAMACION_USUARIO}")
        emisor, sujeto = settings.OIDC_EMISOR, str(oidc["sub"])
        with transaction.atomic():
            usuario = (
                Usuario.objects.select_for_update().filter(oidc_emisor=emisor, oidc_sujeto=sujeto).first()
            )
            if usuario is None:
                # La primera vez, la cuenta que ya existe con ese nombre (del directorio), si no es de otra persona
                # del proveedor ni la cuenta de emergencia.
                usuario = Usuario.objects.select_for_update().filter(username=nombre).first()
                if usuario is not None and (usuario.oidc_sujeto or usuario.has_usable_password()):
                    raise SinPermiso
                if usuario is None:
                    usuario = Usuario(username=nombre)
                    usuario.set_unusable_password()
                usuario.oidc_emisor, usuario.oidc_sujeto = emisor, sujeto
            elif usuario.username != nombre:
                if Usuario.objects.filter(username=nombre).exclude(pk=usuario.pk).exists():
                    raise SinPermiso  # el nombre nuevo ya es de otra cuenta
                usuario.username = nombre
            if not usuario.is_active and usuario.pk:
                raise SinPermiso
            usuario.first_name = str(oidc.get("given_name") or "")[:150]
            usuario.last_name = str(oidc.get("family_name") or "")[:150]
            usuario.email = str(oidc.get("email") or "")[:254]
            usuario.save()
            usuario.groups.set(Group.objects.get_or_create(name=rol)[0] for rol in suyos)
        return usuario
