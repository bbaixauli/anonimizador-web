"""Pruebas de conexión con los servicios externos. Ningún mensaje incluye direcciones ni claves."""

import json
import logging
import smtplib
import time
import uuid
from dataclasses import dataclass

import httpx
import ldap
from django.conf import settings
from django.core.cache import cache
from django.core.mail import get_connection
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

from motor import red
from motor.llm import parametros, razonamiento
from usuarios import oidc
from usuarios.ldap import bases_inexistentes, grupos_con_problemas, motivo

from .valores import leer

log = logging.getLogger(__name__)


class Fallo(Exception):
    pass


def directorio() -> str:
    """El directorio LDAP y el proveedor OpenID Connect, los que estén configurados."""
    ldap_, oidc_ = getattr(settings, "AUTH_LDAP_SERVER_URI", ""), settings.OIDC_EMISOR
    if not ldap_ and not oidc_:
        raise Fallo(_("No está configurado: falta LDAP_SERVIDOR u OIDC_EMISOR."))
    return " ".join(([_directorio_ldap()] if ldap_ else []) + ([_proveedor_oidc()] if oidc_ else []))


def _proveedor_oidc() -> str:
    cache.delete_many([f"oidc:configuracion:{settings.OIDC_EMISOR}", f"oidc:claves:{settings.OIDC_EMISOR}"])
    try:
        oidc.configuracion()
        claves = oidc._claves()
    except oidc.ErrorOIDC as e:
        raise Fallo(
            _("El proveedor OpenID Connect no responde bien (%(error)s).") % {"error": e.detalle}
        ) from e
    if not claves.keys:
        raise Fallo(_("El proveedor OpenID Connect no publica claves para comprobar los tokens."))
    return _("El proveedor OpenID Connect responde. El cliente y los grupos se comprueban al entrar con él.")


def _directorio_ldap() -> str:
    c = ldap.initialize(settings.AUTH_LDAP_SERVER_URI)
    try:
        for opcion, valor in settings.AUTH_LDAP_CONNECTION_OPTIONS.items():
            c.set_option(opcion, valor)
        if settings.AUTH_LDAP_START_TLS:
            c.start_tls_s()
        c.simple_bind_s(settings.AUTH_LDAP_BIND_DN, settings.AUTH_LDAP_BIND_PASSWORD)
        problemas = bases_inexistentes(c) + grupos_con_problemas(c)
    except ldap.INVALID_CREDENTIALS as e:
        raise Fallo(_("El directorio rechaza la cuenta de consulta.")) from e
    except ldap.LDAPError as e:
        raise Fallo(_("No hay conexión con el directorio (%(error)s).") % {"error": motivo(e)}) from e
    finally:
        c.unbind_s()
    if problemas:
        raise Fallo("; ".join(problemas) + ".")
    cifrado = settings.AUTH_LDAP_START_TLS or "ldap://" not in settings.AUTH_LDAP_SERVER_URI
    if not cifrado:
        return _("Hay conexión, pero NO está cifrada: las contraseñas viajan en claro por la red.")
    return _("Hay conexión cifrada y la búsqueda encuentra todos los grupos configurados.")


def modelo() -> str:
    if not settings.LITELLM_BASE_URL:
        raise Fallo(_("No está configurado: falta LITELLM_BASE_URL."))
    from .modelos_litellm import olvidar

    olvidar()  # la página vuelve a pedir la lista de modelos: puede haber cambiado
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
    limite = time.monotonic() + PRESUPUESTO
    adicionales = p.adicionales or {}
    prueba = _responde(p.deteccion, adicionales, min(p.espera, ESPERA_PRUEBA))
    texto = _(
        "Hay conexión, los modelos configurados están disponibles y el de detección ha respondido "
        "a una petición de prueba en %(s).1f s."
    ) % {"s": prueba.segundos}
    if adicionales:
        texto += " " + _("Acepta los parámetros adicionales.")
    if not prueba.razona:
        return texto
    return Atencion(f"{texto} {_quitar_razonamiento(p.deteccion, adicionales, prueba, limite)}")


class Atencion(str):
    """Resultado correcto, pero con algo que conviene corregir: se muestra como advertencia."""


# Por debajo del tiempo máximo del servidor web (300 s).
ESPERA_PRUEBA = 240
PRESUPUESTO = 270  # para todas las peticiones de la comprobación
ESPERA_ALTERNATIVA = 60
# Para responder «OK» bastan unos pocos tokens: muchos más indican que el modelo razona aunque no lo diga.
TOKENS_RESPUESTA = 50
# Formas conocidas de quitar o reducir el razonamiento, según el modelo que haya detrás de LiteLLM.
SIN_RAZONAMIENTO = (
    {"reasoning_effort": "none"},
    {"reasoning_effort": "minimal"},
    {"reasoning_effort": "disable"},
    {"chat_template_kwargs": {"enable_thinking": False}},
    {"think": False},
)


@dataclass
class Prueba:
    segundos: float
    razona: str  # por qué se sabe que razona; vacío si no
    tokens: int  # de razonamiento, o de salida si el servidor no los distingue


def _analizar(datos: dict, segundos: float) -> Prueba:
    mensaje = datos["choices"][0]["message"]
    consumo = datos.get("usage") or {}
    salida = consumo.get("completion_tokens") or 0
    if n := razonamiento(consumo):
        return Prueba(segundos, _("ha usado %(n)s tokens de razonamiento") % {"n": n}, n)
    if (
        mensaje.get("reasoning_content")
        or mensaje.get("reasoning")
        or "<think>" in (mensaje.get("content") or "")
    ):
        return Prueba(segundos, _("devuelve su razonamiento junto a la respuesta"), salida)
    if salida > TOKENS_RESPUESTA:
        return Prueba(
            segundos,
            _("ha usado %(n)s tokens para responder «OK», lo normal es menos de 10") % {"n": salida},
            salida,
        )
    return Prueba(segundos, "", salida)


def _peticion(nombre: str, adicionales: dict, espera: float) -> Prueba:
    cuerpo = {"model": nombre, "messages": [{"role": "user", "content": "Responde solo: OK"}]}
    t0 = time.perf_counter()
    with red.cliente(
        settings.CERTIFICADO_CA,
        headers=settings.LITELLM_CABECERAS,
        timeout=httpx.Timeout(espera, connect=10),
    ) as c:
        r = c.post(f"{settings.LITELLM_BASE_URL}/chat/completions", json=cuerpo | parametros(adicionales))
        r.raise_for_status()
        return _analizar(r.json(), time.perf_counter() - t0)


def _responde(nombre: str, adicionales: dict, espera: float) -> Prueba:
    """Pide al modelo una respuesta mínima, con los mismos parámetros que el proceso, y mide lo que tarda.

    La lista de modelos puede funcionar aunque las peticiones de respuesta se queden colgadas: un proxy que
    no deja pasar el POST, un modelo que tarda en cargarse o un servidor detrás de LiteLLM que no responde.
    """
    try:
        return _peticion(nombre, adicionales, espera)
    except httpx.TimeoutException as e:
        raise Fallo(
            _(
                "Hay conexión, pero el modelo de detección no responde a una petición de prueba en "
                "%(s)d s: los documentos se quedarían esperando. Revisa que el proxy deje pasar las "
                "peticiones (NO_PROXY si LiteLLM es interno) o pide que revisen el modelo en LiteLLM."
            )
            % {"s": espera}
        ) from e
    except httpx.HTTPStatusError as e:
        codigo = e.response.status_code
        if codigo in (400, 422) and adicionales and _acepta_sin_adicionales(nombre, espera):
            raise Fallo(
                _(
                    "El modelo de detección rechaza los parámetros adicionales (error %(codigo)s): sin ellos "
                    "responde bien. Corrígelos o quítalos."
                )
                % {"codigo": codigo}
            ) from e
        raise Fallo(
            _(
                "Hay conexión, pero el modelo de detección responde a una petición de prueba con el error %(codigo)s."
            )
            % {"codigo": codigo}
        ) from e
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise Fallo(
            _("Hay conexión, pero falla una petición de prueba al modelo de detección (%(error)s).")
            % {"error": red.causa(e)}
        ) from e


def _acepta_sin_adicionales(nombre: str, espera: float) -> bool:
    try:
        _peticion(nombre, {}, min(espera, ESPERA_ALTERNATIVA))
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return False
    return True


def _quitar_razonamiento(nombre: str, adicionales: dict, prueba: Prueba, limite: float) -> str:
    """Prueba las formas conocidas de quitar el razonamiento y propone la primera que funciona."""
    aviso = _("Pero el modelo razona (%(motivo)s): es más lento y no mejora la detección.") % {
        "motivo": prueba.razona
    }
    rechazadas, reduce = [], None
    for opcion in SIN_RAZONAMIENTO:
        if all(adicionales.get(k) == v for k, v in opcion.items()):
            continue  # ya está puesta
        espera = min(ESPERA_ALTERNATIVA, limite - time.monotonic())
        if espera < 5:
            break
        try:
            otra = _peticion(nombre, adicionales | opcion, espera)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            rechazadas.append(opcion)
            continue
        propuesta = json.dumps(adicionales | opcion, ensure_ascii=False)
        if not otra.razona:
            return f"{aviso} " + _(
                "Con %(parametros)s en «Parámetros adicionales del modelo de detección» deja de razonar y "
                "responde en %(s).1f s."
            ) % {"parametros": propuesta, "s": otra.segundos}
        if otra.tokens < prueba.tokens and (reduce is None or otra.tokens < reduce[1]):
            reduce = (propuesta, otra.tokens)
    if reduce:
        return f"{aviso} " + _(
            "Con %(parametros)s en «Parámetros adicionales del modelo de detección» razona menos (%(n)s tokens). "
            "Si es posible, elige un modelo sin razonamiento."
        ) % {"parametros": reduce[0], "n": reduce[1]}
    return f"{aviso} " + _(
        "Ninguna de las formas conocidas de quitarlo funciona con este modelo. Elige un modelo sin razonamiento."
    )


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
            modelo = Modelo(c, p.vision, intentos=1, parametros=parametros(p.adicionales_vision))
            lineas = transcribir(modelo, _imagen_de_prueba(), uso)
        except ErrorLLM as e:
            texto = _("El modelo no ha transcrito la imagen de prueba (%(error)s).") % {"error": str(e)[:80]}
            if p.adicionales_vision and str(e).startswith(("HTTP 400", "HTTP 422")):
                texto += " " + _("Puede que no admita los parámetros adicionales del modelo con visión.")
            raise Fallo(texto) from e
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


def _eicar() -> bytes:
    """El fichero de prueba estándar de los antivirus. Se compone aquí para que el código fuente no lo contenga
    y no lo detecte el antivirus de quien tenga el repositorio."""
    return (r"X5O!P%@AP[4\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*").encode()


def antivirus() -> str:
    from trabajos import antivirus as clamav

    if not clamav.activo():
        raise Fallo(
            _("No está configurado: falta CLAMAV. Los ficheros se aceptan sin analizarlos con antivirus.")
        )
    try:
        limpio = clamav.analizar(b"anonimizador: prueba de conexion", espera=10)
        amenaza = clamav.analizar(_eicar(), espera=10)
    except clamav.NoDisponible as e:
        raise Fallo(
            _("No hay conexión con el antivirus: no se acepta ningún fichero hasta que responda (%(error)s).")
            % {"error": type(e.__cause__).__name__ if e.__cause__ else str(e)}
        ) from e
    if limpio is not None:
        raise Fallo(_("El antivirus responde, pero da por infectado un texto inofensivo."))
    if amenaza is None:
        raise Fallo(
            _("El antivirus responde, pero no detecta el fichero de prueba EICAR: revisa sus firmas.")
        )
    return _("El antivirus responde y detecta el fichero de prueba EICAR.")


def almacen() -> str:
    from trabajos import almacen as s3

    almacen = s3.s3()
    if almacen is None:
        return _(
            "No se usa almacenamiento de objetos: el contenido de los documentos se guarda en la base de datos."
        )
    empieza = time.monotonic()
    try:
        problemas = almacen.problemas()
        if problemas:
            raise Fallo(
                _("El bucket tiene %(problemas)s: lo que se borra seguiría guardado. Desactívalo.")
                % {"problemas": _(" y ").join(str(PROBLEMAS_ALMACEN[p]) for p in problemas)}
            )
        prueba = uuid.uuid4().bytes * 64
        clave = almacen.subir(prueba)
        try:
            leido = almacen.leer(clave)
        finally:
            almacen.borrar([clave])
    except (s3.ErrorAlmacen, s3.ContenidoPerdido) as e:
        raise Fallo(
            _("El almacenamiento de objetos no responde o rechaza la operación (%(error)s).") % {"error": e}
        ) from e
    if leido != prueba:
        raise Fallo(_("El almacenamiento de objetos no devuelve lo mismo que se ha guardado."))
    texto = _(
        "El almacenamiento de objetos responde, el bucket no tiene versionado ni bloqueo de objetos, y se ha "
        "guardado, leído y borrado un objeto de prueba en %(s).1f s."
    ) % {"s": time.monotonic() - empieza}
    if settings.ALMACEN_S3_URL.startswith("http://"):
        return Atencion(
            texto
            + " "
            + _("La conexión NO está cifrada: solo es aceptable dentro de la red de los contenedores.")
        )
    return texto


PROBLEMAS_ALMACEN = {"versionado": _lazy("versionado"), "bloqueo_de_objetos": _lazy("bloqueo de objetos")}

COMPROBACIONES = {
    "directorio": directorio,
    "modelo": modelo,
    "vision": vision,
    "correo": correo,
    "antivirus": antivirus,
    "almacen": almacen,
}


def comprobar(nombre: str) -> tuple[bool, str]:
    try:
        return True, COMPROBACIONES[nombre]()
    except Fallo as e:
        log.warning("falla la conexión con %s: %s", nombre, type(e.__cause__).__name__)
        return False, str(e)
