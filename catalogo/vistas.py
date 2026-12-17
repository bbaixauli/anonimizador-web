import uuid

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from auditoria.models import Operacion
from auditoria.registro import registrar
from motor.propios import PatronCostoso, Propio
from nucleo.tablas import Columna, Tabla
from parametros.navegacion import lateral
from parametros.valores import leer
from trabajos import modelo
from trabajos.errores import ErrorProceso
from usuarios.roles import Permiso

from . import perfiles as perfiles_
from .formularios import FormularioInfotipo, FormularioLista, FormularioPerfil
from .importar import genericos
from .infotipos import descripcion_para_el_modelo, disponibles
from .models import InfotipoPropio, ListaExcepciones, Perfil, PerfilPorDefecto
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
    listado = Tabla(
        request,
        InfotipoPropio.objects.del_ambito(propietario),
        [
            Columna(_("Nombre"), "nombre"),
            Columna(_("Etiqueta"), "etiqueta"),
            Columna(_("Estado"), "activo"),
            Columna(_("Acciones"), oculta=True),
        ],
        "nombre",
    )
    return render(
        request,
        "catalogo/infotipos.html",
        _contexto(request, global_, infotipos=listado.pagina, tabla=listado, plantillas=PLANTILLAS),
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


def _borrar(request, modelo, pk, global_, operacion, lista: str, mensaje: str):
    propietario = _ambito(request, global_)
    elemento = get_object_or_404(modelo.objects.del_ambito(propietario), pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            elemento.delete()
            registrar(operacion, request=request, motivo="global" if global_ else "personal")
        messages.success(request, mensaje)
        return redirect(_vista(global_, lista))
    return render(
        request,
        "catalogo/borrar.html",
        _contexto(request, global_, elemento=elemento, volver=_vista(global_, lista)),
    )


@require_http_methods(["GET", "HEAD", "POST"])
def borrar_infotipo(request, pk, global_=False):
    mensaje = _("El tipo de dato se ha borrado. Los trabajos ya hechos no cambian.")
    return _borrar(request, InfotipoPropio, pk, global_, Operacion.BORRAR_INFOTIPO, "infotipos", mensaje)


@require_safe
def listas(request, global_=False):
    propietario = _ambito(request, global_)
    filas = [
        (lista, len(lista.abrir().get("terminos", [])))
        for lista in ListaExcepciones.objects.del_ambito(propietario)
    ]
    listado = Tabla(
        request,
        filas,
        [
            Columna(_("Nombre"), lambda f: f[0].nombre.casefold(), clave="nombre"),
            Columna(_("Términos"), lambda f: f[1], numero=True, clave="terminos"),
            Columna(_("Acciones"), oculta=True),
        ],
        "nombre",
    )
    return render(
        request, "catalogo/listas.html", _contexto(request, global_, listas=listado.pagina, tabla=listado)
    )


@require_http_methods(["GET", "HEAD", "POST"])
def lista(request, pk=None, global_=False):
    propietario = _ambito(request, global_)
    existentes = ListaExcepciones.objects.del_ambito(propietario)
    actual = get_object_or_404(existentes, pk=pk) if pk else None
    # La administración puede limitar una lista global a cualquier tipo de dato global o predefinido.
    opciones = {"disponibles": disponibles(request.user if not global_ else None), "existentes": existentes}
    if request.method == "POST":
        form = FormularioLista(request.POST, request.FILES, actual=actual, **opciones)
        if form.is_valid():
            elemento = actual or ListaExcepciones(propietario=propietario)
            elemento.nombre = form.cleaned_data["nombre"]
            elemento.poner(form.definicion())
            with transaction.atomic():
                elemento.save()
                registrar(
                    Operacion.CAMBIAR_LISTA if actual else Operacion.CREAR_LISTA,
                    request=request,
                    motivo="global" if global_ else "personal",
                    registros=len(form.informe.terminos),
                )
            _informar(request, form)
            return redirect(_vista(global_, "listas"))
    else:
        form = FormularioLista(
            initial=FormularioLista.iniciales(actual) if actual else None, actual=actual, **opciones
        )
    return render(request, "catalogo/lista.html", _contexto(request, global_, actual=actual, form=form))


def _informar(request, form) -> None:
    informe = form.informe
    messages.success(
        request,
        ngettext(
            "La lista se ha guardado con %(n)s término.",
            "La lista se ha guardado con %(n)s términos.",
            len(informe.terminos),
        )
        % {"n": len(informe.terminos)},
    )
    if informe.duplicados:
        messages.info(
            request,
            ngettext(
                "Se ha descartado %(n)s término repetido.",
                "Se han descartado %(n)s términos repetidos.",
                informe.duplicados,
            )
            % {"n": informe.duplicados},
        )
    if informe.errores:
        messages.warning(
            request, _("No se han importado algunas líneas: %(e)s") % {"e": " ".join(informe.errores[:10])}
        )
    if dudosos := genericos(informe.terminos, form.cleaned_data["completa"]):
        messages.warning(
            request,
            _(
                "Revisa estos términos: son muy cortos o muy frecuentes, y pueden dejar visibles datos que sí habría "
                "que ocultar: %(t)s"
            )
            % {"t": ", ".join(dudosos[:15])},
        )


@require_http_methods(["GET", "HEAD", "POST"])
def borrar_lista(request, pk, global_=False):
    mensaje = _("La lista se ha borrado. Los trabajos ya hechos no cambian.")
    return _borrar(request, ListaExcepciones, pk, global_, Operacion.BORRAR_LISTA, "listas", mensaje)


def _ambito_lectura(request, global_: bool):
    """Perfiles de los que se puede partir: la administración, de los globales; cada persona, de los que ve."""
    propietario = _ambito(request, global_)
    return Perfil.objects.del_ambito(None) if global_ else perfiles_.visibles(propietario)


@require_safe
def perfiles(request, global_=False):
    propietario = _ambito(request, global_)
    listado = Tabla(
        request,
        Perfil.objects.del_ambito(propietario),
        [Columna(_("Nombre"), "nombre"), Columna(_("Acciones"), oculta=True)],
        "nombre",
    )
    contexto = {
        "perfiles": listado.pagina,
        "tabla": listado,
        "globales": [] if global_ else Perfil.objects.del_ambito(None),
        "elegibles": _ambito_lectura(request, global_),
        "defecto": PerfilPorDefecto.objects.filter(usuario=propietario).first(),
        "sistema": None if global_ else PerfilPorDefecto.objects.filter(usuario=None).first(),
    }
    return render(request, "catalogo/perfiles.html", _contexto(request, global_, **contexto))


@require_http_methods(["GET", "HEAD", "POST"])
def perfil(request, pk=None, global_=False):
    propietario = _ambito(request, global_)
    existentes = Perfil.objects.del_ambito(propietario)
    actual = get_object_or_404(existentes, pk=pk) if pk else None
    usuario = None if global_ else request.user
    opciones = {
        "disponibles": disponibles(usuario),
        "listas": [
            (
                str(x.pk),
                f"{x.nombre} ({_('global')})" if x.propietario_id is None and not global_ else x.nombre,
            )
            for x in (
                ListaExcepciones.objects.del_ambito(None)
                if global_
                else ListaExcepciones.objects.visibles(usuario)
            )
        ],
        "existentes": existentes,
        "actual": actual,
    }
    if request.method == "POST":
        form = FormularioPerfil(request.POST, **opciones)
        if form.is_valid():
            elemento = actual or Perfil(propietario=propietario)
            elemento.nombre = form.cleaned_data["nombre"]
            elemento.poner(perfiles_.definicion(form.cleaned_data))
            with transaction.atomic():
                elemento.save()
                registrar(
                    Operacion.CAMBIAR_PERFIL if actual else Operacion.CREAR_PERFIL,
                    request=request,
                    motivo="global" if global_ else "personal",
                )
            messages.success(request, _("El perfil se ha guardado."))
            return redirect(_vista(global_, "perfiles"))
    elif actual:
        form = FormularioPerfil(initial=perfiles_.iniciales(actual), **opciones)
    elif desde := request.GET.get("desde"):
        # Duplicar: se parte de una copia, que no se guarda hasta que se envía el formulario.
        origen = get_object_or_404(_ambito_lectura(request, global_), pk=_uuid(desde))
        iniciales = perfiles_.iniciales(origen)
        iniciales["nombre"] = _("Copia de %(nombre)s") % {"nombre": origen.nombre}
        form = FormularioPerfil(initial=iniciales, **opciones)
    else:
        form = FormularioPerfil(**opciones)
    return render(request, "catalogo/perfil.html", _contexto(request, global_, actual=actual, form=form))


def _uuid(valor: str):
    try:
        return uuid.UUID(valor)
    except ValueError:
        raise Http404 from None


@require_http_methods(["GET", "HEAD", "POST"])
def borrar_perfil(request, pk, global_=False):
    mensaje = _("El perfil se ha borrado. Los trabajos ya hechos no cambian.")
    return _borrar(request, Perfil, pk, global_, Operacion.BORRAR_PERFIL, "perfiles", mensaje)


@require_POST
def perfil_por_defecto(request, global_=False):
    propietario = _ambito(request, global_)
    elegido = request.POST.get("perfil")
    perfil = get_object_or_404(_ambito_lectura(request, global_), pk=_uuid(elegido)) if elegido else None
    with transaction.atomic():
        PerfilPorDefecto.poner(propietario, perfil)
        registrar(Operacion.PERFIL_POR_DEFECTO, request=request, motivo="global" if global_ else "personal")
    messages.success(request, _("Se ha cambiado el perfil por defecto."))
    return redirect(_vista(global_, "perfiles"))
