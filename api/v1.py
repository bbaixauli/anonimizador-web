"""API para procesar lotes con un token cuya configuración se fijó al crearlo.

Quien llama solo envía los ficheros: ninguna petición puede cambiar la configuración. Las respuestas y los errores
identifican los documentos por su posición en el lote y nunca contienen nombres de fichero ni datos.
"""

import functools
import json

from django.contrib.auth.decorators import login_not_required
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from nucleo.peticiones import direccion
from parametros.valores import leer
from trabajos import consumo, empaquetado, subida
from trabajos.models import Contenido, Documento, Trabajo
from usuarios.ldap import sigue_con_acceso
from usuarios.oidc import por_renovar

from .models import Token, resumen

MENSAJES = {
    "api_desactivada": "La API no está activada en esta instalación.",
    "token_ausente": "Falta la cabecera «Authorization: Bearer <token>».",
    "token_no_valido": "El token no existe, ha caducado o se ha revocado.",
    "direccion_no_permitida": "El token no admite peticiones desde esta dirección.",
    "cuenta_sin_acceso": "La cuenta propietaria del token ya no tiene acceso a la aplicación.",
    "acceso_por_renovar": "La cuenta propietaria del token debe volver a entrar en la aplicación para que funcione.",
    "no_encontrado": "No existe ningún lote con ese identificador creado con este token.",
    "sin_ficheros": "Envía los documentos en el campo «ficheros» de un formulario multipart.",
    "demasiados_ficheros": "El lote supera el número máximo de documentos.",
    "ficheros_rechazados": "Algún documento no se admite. No se ha creado el lote.",
    "limite_superado": "Se supera un límite de uso. No se ha creado el lote.",
    "lote_en_proceso": "El lote todavía se está procesando.",
    "sin_resultados": "Ningún documento del lote ha superado la verificación.",
    "almacen_no_disponible": "El almacenamiento de documentos no responde. Vuelve a intentarlo más tarde.",
    "contenido_perdido": "El contenido ya no está disponible.",
    "idempotencia_no_valida": "La cabecera «Idempotency-Key» admite hasta 100 caracteres visibles.",
}


def error(estado: int, codigo: str, **extra) -> JsonResponse:
    return JsonResponse({"error": {"codigo": codigo, "mensaje": MENSAJES[codigo], **extra}}, status=estado)


def _auditar(operacion, request, token=None, resultado=Resultado.CORRECTO, **detalle):
    if token:
        detalle["token"] = str(token.pk)
    registrar(operacion, resultado, request=request, canal="api", **detalle)


def con_token(vista):
    """Autentica con el token y pone a su propietario en `request.user`. Sin sesión, CSRF ni redirecciones."""

    @functools.wraps(vista)
    @csrf_exempt
    @login_not_required
    def envoltura(request, *args, **kwargs):
        if not leer("api").activa:
            return error(503, "api_desactivada")
        cabecera = request.headers.get("Authorization", "")
        if not cabecera.startswith("Bearer "):
            return error(401, "token_ausente")
        token = Token.objects.select_related("propietario").filter(hash=resumen(cabecera[7:].strip())).first()
        motivo = None
        if token is None or not token.vigente:
            motivo, estado = "token_no_valido", 401
        elif not token.admite(direccion(request)):
            motivo, estado = "direccion_no_permitida", 403
        elif not sigue_con_acceso(token.propietario):
            propietario = token.propietario
            renovar = propietario.oidc_sujeto and propietario.is_active and por_renovar(propietario)
            motivo, estado = ("acceso_por_renovar" if renovar else "cuenta_sin_acceso"), 403
        if motivo:
            if token:
                request.user = token.propietario
            _auditar(Operacion.ACCESO_DENEGADO, request, token, Resultado.RECHAZADO, motivo=motivo)
            return error(estado, motivo)
        request.user = token.propietario
        Token.objects.filter(pk=token.pk).update(usado=timezone.now())
        return vista(request, token, *args, **kwargs)

    return envoltura


def _fecha(valor):
    return valor.isoformat() if valor else None


def _lote(t: Trabajo) -> dict:
    documentos = []
    for d in t.documentos.order_by("orden"):
        documentos.append(
            {
                "posicion": d.orden,
                "estado": d.estado,
                "progreso": 100 if d.acabado else d.progreso,
                "error": {"codigo": d.error, "mensaje": d.mensaje_error} if d.error else None,
                "avisos": list(d.avisos),
                "datos": d.resumen,
                "datos_restantes": json.loads(d.abrir(Contenido.Tipo.RESTANTES) or "[]")
                if "datos_restantes" in d.avisos
                else [],
            }
        )
    return {
        "id": str(t.pk),
        "estado": t.estado,
        "progreso": t.progreso,
        "creado": _fecha(t.creado),
        "terminado": _fecha(t.terminado),
        "caduca": _fecha(t.caduca),
        "documentos": documentos,
        "motivo": {"codigo": t.motivo, "mensaje": str(t.mensaje_motivo)} if t.motivo else None,
    }


def _suyo(token: Token, pk) -> Trabajo | None:
    return Trabajo.objects.filter(pk=pk, token=token, propietario=token.propietario).first()


@con_token
@require_http_methods(["POST"])
def lotes(request, token: Token):
    clave = request.headers.get("Idempotency-Key", "").strip()
    if len(clave) > 100 or (clave and not clave.isprintable()):
        return error(400, "idempotencia_no_valida")
    if clave and (anterior := Trabajo.objects.filter(token=token, idempotencia=clave).first()):
        return JsonResponse(_lote(anterior), status=200)
    ficheros = request.FILES.getlist("ficheros")
    if not ficheros:
        return error(400, "sin_ficheros")
    if len(ficheros) > (maximo := leer("documentos").ficheros):
        return error(400, "demasiados_ficheros", maximo=maximo)
    aceptados, rechazos = [], []
    for posicion, f in enumerate(ficheros, 1):
        try:
            aceptados.append(subida.recibir(f, request))
        except subida.Rechazo as r:
            rechazos.append({"posicion": posicion, "motivo": r.codigo, "mensaje": str(r.mensaje)})
    if rechazos:
        return error(400, "ficheros_rechazados", documentos=rechazos)
    try:
        with transaction.atomic():
            t = Trabajo.borrador(token.propietario, Trabajo.Tipo.LOTE)
            Trabajo.objects.filter(pk=t.pk).update(token=token, idempotencia=clave)
            t.refresh_from_db()
            subida.guardar(t, aceptados)
            t.guardar_privado(token.abrir_privado())
            superados = t.enviar(dict(token.configuracion))
    except consumo.LimiteSuperado as e:
        claves = [s.clave for s in e.superados]
        _auditar(Operacion.SUPERAR_LIMITE, request, token, Resultado.RECHAZADO, limites=claves)
        return error(429, "limite_superado", limites=claves)
    except IntegrityError:  # otra petición con la misma clave se ha adelantado
        return JsonResponse(_lote(Trabajo.objects.get(token=token, idempotencia=clave)), status=200)
    _auditar(Operacion.CREAR_TRABAJO, request, token, trabajo=t.pk, tipo=t.tipo, documentos=len(aceptados))
    if superados:
        _auditar(Operacion.SUPERAR_LIMITE, request, token, limites=[s.clave for s in superados])
    t.refresh_from_db()  # la comprobación de los ficheros puede haber terminado ya
    respuesta = _lote(t) | {"avisos": [s.clave for s in superados]}
    estado = 202 if t.estado == Trabajo.Estado.VALIDANDO else 201
    return JsonResponse(respuesta, status=estado, headers={"Location": f"/api/v1/lotes/{t.pk}/"})


@con_token
@require_http_methods(["GET", "DELETE"])
def lote(request, token: Token, pk):
    t = _suyo(token, pk)
    if t is None:
        return error(404, "no_encontrado")
    if request.method == "GET":
        return JsonResponse(_lote(t))
    if t.activo:
        t.cancelar()
        _auditar(Operacion.CANCELAR_TRABAJO, request, token, trabajo=t.pk, tipo=t.tipo)
    t.delete()
    _auditar(Operacion.BORRAR_TRABAJO, request, token, trabajo=pk, tipo=Trabajo.Tipo.LOTE)
    return HttpResponse(status=204)


@con_token
@require_http_methods(["GET"])
def zip(request, token: Token, pk):
    t = _suyo(token, pk)
    if t is None:
        return error(404, "no_encontrado")
    if t.activo:
        return error(409, "lote_en_proceso")
    terminados = t.documentos.filter(estado=Documento.Estado.TERMINADO).count()
    if not terminados:
        return error(409, "sin_resultados")
    _auditar(Operacion.DESCARGAR_RESULTADO, request, token, trabajo=t.pk, tipo=t.tipo, documentos=terminados)
    nombres = {c: i["nombre"] for c, i in t.abrir_privado().get("infotipos", {}).items()}
    sufijo = "pseudonimizado" if t.configuracion.get("procedimiento") == "pseudonimizar" else "anonimizado"
    cabeceras = {"Content-Disposition": f'attachment; filename="lote-{t.creado:%Y%m%d-%H%M}-{sufijo}.zip"'}
    return StreamingHttpResponse(
        empaquetado.generar(t, nombres), content_type="application/zip", headers=cabeceras
    )
