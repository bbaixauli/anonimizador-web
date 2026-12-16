from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from nucleo.contraste import parejas
from usuarios.roles import Permiso

from .comprobaciones import COMPROBACIONES, comprobar
from .navegacion import lateral
from .secciones import SECCIONES
from .valores import guardar, leer

administrador = permission_required(Permiso.ADMINISTRAR, raise_exception=True)
CONEXIONES = {
    "modelo": "modelo",
    "lectura": "vision",
    "seguridad": "directorio",
    "avisos": "correo",
}  # sección: servicio


@administrador
@require_http_methods(["GET", "HEAD", "POST"])
def seccion(request, nombre="modelo"):
    if nombre not in SECCIONES:
        raise Http404
    if request.method == "POST" and "restaurar" in request.POST and nombre == "apariencia":
        defectos = {k: c.initial for k, c in SECCIONES[nombre].base_fields.items()}
        if cambios := guardar(nombre, defectos, request.user):
            registrar(Operacion.CAMBIAR_CONFIGURACION, request=request, parametros=cambios)
        messages.success(request, _("Se han restaurado los valores por defecto."))
        return redirect("configuracion", nombre)
    if request.method == "POST":
        f = SECCIONES[nombre](request.POST)
        if f.is_valid():
            if cambios := guardar(nombre, f.cleaned_data, request.user):
                registrar(Operacion.CAMBIAR_CONFIGURACION, request=request, parametros=cambios)
            messages.success(request, _("Los cambios se han guardado."))
            return redirect("configuracion", nombre)
    else:
        f = SECCIONES[nombre](initial=vars(leer(nombre)))
    contexto = {
        "form": f,
        "nombre": nombre,
        "lateral": lateral(request, True),
        "conexion": CONEXIONES.get(nombre),
    }
    if nombre == "apariencia":
        contexto["contrastes"] = parejas(vars(leer(nombre)))
    return render(request, "parametros/seccion.html", contexto)


@administrador
@require_POST
def conexion(request, servicio):
    if servicio not in COMPROBACIONES:
        raise Http404
    bien, mensaje = comprobar(servicio)
    registrar(
        Operacion.COMPROBAR_CONEXION,
        Resultado.CORRECTO if bien else Resultado.ERROR,
        request=request,
        motivo=servicio,
    )
    (messages.success if bien else messages.error)(request, mensaje)
    return redirect("configuracion", next(s for s, c in CONEXIONES.items() if c == servicio))
