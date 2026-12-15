from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from auditoria.models import Operacion
from auditoria.registro import registrar
from usuarios.roles import Permiso

from . import correspondencias as tabla
from .models import Correspondencias, Trabajo

usuario = permission_required(Permiso.CREAR_TRABAJOS, raise_exception=True)


def propio(request, pk) -> Trabajo:
    """El trabajo, solo si es de quien lo pide. Si no, la respuesta es la misma que si no existiera."""
    return get_object_or_404(Trabajo.objects.de(request.user), pk=pk)


@usuario
@require_safe
def detalle(request, pk):
    t = propio(request, pk)
    # Solo quien puede descargar la tabla llega a saber que existe.
    tabla_hasta = None
    if request.user.has_perm(Permiso.DESCARGAR_CORRESPONDENCIAS):
        tabla_hasta = (
            Correspondencias.objects.vigentes().filter(trabajo=t).values_list("caduca", flat=True).first()
        )
    contexto = {"trabajo": t, "documentos": t.documentos.all(), "tabla_hasta": tabla_hasta}
    return render(request, "trabajos/detalle.html", contexto)


@usuario
@require_POST
def cancelar(request, pk):
    t = propio(request, pk)
    if t.cancelar():
        registrar(Operacion.CANCELAR_TRABAJO, request=request, trabajo=t.pk, tipo=t.tipo)
        messages.success(request, _("El trabajo se ha cancelado y su contenido se ha borrado."))
    else:
        messages.info(request, _("El trabajo ya había terminado."))
    return redirect("trabajo", t.pk)


# El permiso se comprueba antes de buscar el trabajo: sin él, la respuesta no depende de si hay algo.
con_correspondencias = permission_required(Permiso.DESCARGAR_CORRESPONDENCIAS, raise_exception=True)


def _tabla(request, pk) -> Correspondencias:
    return get_object_or_404(
        Correspondencias.objects.vigentes().filter(trabajo__in=Trabajo.objects.de(request.user)), pk=pk
    )


@con_correspondencias
@require_safe
def correspondencias(request, pk):
    c = _tabla(request, pk)
    datos = tabla.csv(c)
    if request.method == "GET":
        registrar(Operacion.DESCARGAR_CORRESPONDENCIAS, request=request, trabajo=pk)
    nombre = f"correspondencias-{str(pk)[:8]}.csv"
    cabeceras = {"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"}
    return HttpResponse(datos, content_type="text/csv; charset=utf-8", headers=cabeceras)


@con_correspondencias
@require_http_methods(["GET", "HEAD", "POST"])
def borrar_correspondencias(request, pk):
    c = _tabla(request, pk)
    if request.method != "POST":
        return render(request, "trabajos/borrar_correspondencias.html", {"trabajo": c.trabajo})
    c.delete()
    registrar(Operacion.BORRAR_CORRESPONDENCIAS, request=request, trabajo=pk)
    messages.success(request, _("La tabla de correspondencias se ha borrado."))
    return redirect("trabajo", pk)
