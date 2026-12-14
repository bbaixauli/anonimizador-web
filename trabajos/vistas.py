from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST, require_safe

from auditoria.models import Operacion
from auditoria.registro import registrar
from usuarios.roles import Permiso

from .models import Trabajo

usuario = permission_required(Permiso.CREAR_TRABAJOS, raise_exception=True)


def propio(request, pk) -> Trabajo:
    """El trabajo, solo si es de quien lo pide. Si no, la respuesta es la misma que si no existiera."""
    return get_object_or_404(Trabajo.objects.de(request.user), pk=pk)


@usuario
@require_safe
def detalle(request, pk):
    t = propio(request, pk)
    return render(request, "trabajos/detalle.html", {"trabajo": t, "documentos": t.documentos.all()})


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
