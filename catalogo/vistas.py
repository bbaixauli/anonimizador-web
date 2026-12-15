from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_safe

from auditoria.models import Operacion
from auditoria.registro import registrar
from motor.propios import PatronCostoso, Propio
from parametros.navegacion import lateral
from parametros.valores import leer
from trabajos import modelo
from trabajos.errores import ErrorProceso
from usuarios.roles import Permiso

from .formularios import FormularioInfotipo
from .infotipos import descripcion_para_el_modelo
from .models import InfotipoPropio
from .plantillas import PLANTILLAS


def _ambito(request, global_: bool):
    """Propietario de lo que se crea y se ve: nadie para lo global, que solo gestiona la administración."""
    permiso = Permiso.ADMINISTRAR if global_ else Permiso.CREAR_TRABAJOS
    if not request.user.has_perm(permiso):
        raise PermissionDenied
    return None if global_ else request.user


def _vista(global_: bool, nombre: str) -> str:
    return f"{nombre}_globales" if global_ else nombre


def _contexto(request, global_, **extra) -> dict:
    return {"global": global_, "lateral": lateral(request, global_)} | extra


@require_safe
def infotipos(request, global_=False):
    propietario = _ambito(request, global_)
    lista = InfotipoPropio.objects.del_ambito(propietario)
    return render(
        request,
        "catalogo/infotipos.html",
        _contexto(request, global_, infotipos=lista, plantillas=PLANTILLAS),
    )


def _probar(form) -> tuple[list[tuple[str, bool]], str]:
    """Trozos del texto de prueba, marcando lo detectado, y un aviso si algo no se ha podido probar."""
    d, texto, aviso = form.cleaned_data, form.cleaned_data["prueba"], ""
    definicion = form.definicion()
    tramos = []
    try:
        propio = Propio("PRUEBA", tuple(definicion["patrones"]), tuple(d["terminos"]), tuple(d["contexto"]))
        tramos += [(x.inicio, x.fin) for x in propio.detectar(texto, 2)]
    except PatronCostoso:
        aviso = _("Alguna expresión tarda demasiado con este texto. Simplifícala.")
    if d["descripcion"]:
        configuracion = {"modelo": vars(leer("modelo"))}
        configuracion["modelo"] |= {"espera": min(20, configuracion["modelo"]["espera"]), "intentos": 1}
        try:
            detecciones, _uso = modelo.detectar(
                texto, configuracion, {"PRUEBA": descripcion_para_el_modelo(d)}, lambda _: None
            )
            tramos += [(x.inicio, x.fin) for x in detecciones]
        except ErrorProceso as e:
            aviso = _("No se ha podido probar la descripción: %(motivo)s") % {"motivo": e.mensaje}
    partes, fin = [], 0
    for a, b in sorted(tramos):
        a = max(a, fin)
        if a < b:
            partes += [(texto[fin:a], False), (texto[a:b], True)]
            fin = b
    return [p for p in [*partes, (texto[fin:], False)] if p[0]], aviso


@require_http_methods(["GET", "HEAD", "POST"])
def infotipo(request, pk=None, global_=False):
    propietario = _ambito(request, global_)
    existentes = InfotipoPropio.objects.del_ambito(propietario)
    actual = get_object_or_404(existentes, pk=pk) if pk else None
    contexto = _contexto(request, global_, actual=actual)
    if request.method == "POST":
        form = FormularioInfotipo(request.POST, existentes=existentes, actual=actual)
        if form.is_valid() and "probar" in request.POST:
            contexto["prueba"], contexto["aviso"] = _probar(form)
        elif form.is_valid():
            i = actual or InfotipoPropio(propietario=propietario)
            d = form.cleaned_data
            i.nombre, i.etiqueta, i.activo = d["nombre"], d["etiqueta"], d["activo"]
            i.poner(form.definicion())
            with transaction.atomic():
                i.save()
                registrar(
                    Operacion.CAMBIAR_INFOTIPO if actual else Operacion.CREAR_INFOTIPO,
                    request=request,
                    motivo="global" if global_ else "personal",
                )
            messages.success(request, _("El tipo de dato se ha guardado."))
            return redirect(_vista(global_, "infotipos"))
    elif actual:
        form = FormularioInfotipo(initial=FormularioInfotipo.iniciales(actual))
    else:
        form = FormularioInfotipo(initial=PLANTILLAS.get(request.GET.get("plantilla"), {}))
    return render(request, "catalogo/infotipo.html", contexto | {"form": form})


@require_http_methods(["GET", "HEAD", "POST"])
def borrar_infotipo(request, pk, global_=False):
    propietario = _ambito(request, global_)
    i = get_object_or_404(InfotipoPropio.objects.del_ambito(propietario), pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            i.delete()
            registrar(Operacion.BORRAR_INFOTIPO, request=request, motivo="global" if global_ else "personal")
        messages.success(request, _("El tipo de dato se ha borrado. Los trabajos ya hechos no cambian."))
        return redirect(_vista(global_, "infotipos"))
    return render(
        request,
        "catalogo/borrar.html",
        _contexto(request, global_, elemento=i, volver=_vista(global_, "infotipos")),
    )
