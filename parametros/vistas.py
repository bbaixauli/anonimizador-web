import base64

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _l
from django.views.decorators.http import require_http_methods, require_POST

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from nucleo.apariencia import IMAGENES, olvidar, vigente
from nucleo.contraste import parejas
from usuarios.roles import Permiso

from . import entorno as configurado
from . import imagenes
from .comprobaciones import COMPROBACIONES, Atencion, comprobar
from .models import Imagen, LogoPermitido
from .navegacion import lateral
from .secciones import SECCIONES
from .valores import guardar, leer

administrador = permission_required(Permiso.ADMINISTRAR, raise_exception=True)
TEXTOS_IMAGENES = [
    (
        "logo",
        _l("Logotipo"),
        _l(
            "Aparece en la cabecera, a 40 píxeles de alto, delante del nombre de la aplicación. Usa la versión en "
            "negativo, que se vea sobre el color de la cabecera."
        ),
    ),
    ("favicon", _l("Favicon"), _l("El icono de la pestaña del navegador. Mejor cuadrado.")),
]
COMPROBAR = _l("Comprobar la conexión")
# Sección: (servicio, qué se comprueba, texto del botón)
CONEXIONES = {
    "modelo": ("modelo", _l("Comprueba el servidor y que ofrece los modelos guardados."), COMPROBAR),
    "lectura": (
        "vision",
        _l("Envía al modelo con visión una imagen con un texto conocido y comprueba que lo lee."),
        _l("Probar el modelo con visión"),
    ),
    "documentos": (
        "antivirus",
        _l("Comprueba que el antivirus responde y detecta el fichero de prueba estándar (EICAR)."),
        _l("Probar el antivirus"),
    ),
    "retencion": (
        "almacen",
        _l(
            "Comprueba el almacenamiento de objetos, si se usa: que el bucket no conserva lo borrado y que se "
            "puede guardar, leer y borrar un objeto."
        ),
        _l("Probar el almacenamiento"),
    ),
    "seguridad": (
        "directorio",
        _l(
            "Comprueba el directorio LDAP y los grupos que dan acceso, y el proveedor OpenID Connect, si se usan."
        ),
        COMPROBAR,
    ),
    "avisos": ("correo", _l("Comprueba el servidor de correo, sin enviar ningún mensaje."), COMPROBAR),
}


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
        valores = vars(leer(nombre))
        contexto["contrastes"] = parejas(valores)
        contexto["contrastes_oscuro"] = parejas(SECCIONES[nombre].oscuros(valores), oscuro=True)
        versiones = vigente()["imagenes"]
        contexto["imagenes_apariencia"] = [
            (
                clave,
                titulo,
                ayuda,
                f"{reverse('imagen', args=[clave])}?v={versiones[clave]}" if clave in versiones else "",
            )
            for clave, titulo, ayuda in TEXTOS_IMAGENES
        ]
    return render(request, "parametros/seccion.html", contexto)


@administrador
@require_POST
def imagen(request, clave):
    """Sube, sustituye o quita el logotipo o el favicon."""
    if clave not in IMAGENES:
        raise Http404
    if "quitar" in request.POST:
        Imagen.objects.filter(clave=clave).delete()
        mensaje = _("Se ha quitado la imagen.")
    else:
        fichero = request.FILES.get("imagen")
        try:
            if fichero is None:
                raise ValidationError(_("Elige una imagen."))
            if fichero.size > imagenes.MAXIMO:
                raise ValidationError(_("La imagen ocupa más de 200 KB."))
            tipo, datos = imagenes.validar(fichero.read())
        except ValidationError as e:
            messages.error(request, e.messages[0])
            return redirect("configuracion", "apariencia")
        Imagen.objects.update_or_create(
            clave=clave, defaults={"tipo": tipo, "datos": datos, "por": request.user}
        )
        mensaje = _("Se ha guardado la imagen.")
    olvidar()
    registrar(Operacion.CAMBIAR_CONFIGURACION, request=request, parametros=[f"apariencia.{clave}"])
    messages.success(request, mensaje)
    return redirect("configuracion", "apariencia")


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
    if not bien:
        messages.error(request, mensaje)
    elif isinstance(mensaje, Atencion):
        messages.warning(request, mensaje)
    else:
        messages.success(request, mensaje)
    return redirect("configuracion", next(s for s, c in CONEXIONES.items() if c[0] == servicio))


@administrador
@require_http_methods(["GET", "HEAD"])
def entorno(request):
    """Qué está configurado en el servidor, sin secretos, y las combinaciones que conviene revisar."""
    return render(
        request,
        "parametros/entorno.html",
        {
            "servicios": configurado.servicios(),
            "capacidad": configurado.capacidad(),
            "avisos": configurado.avisos(),
            "lateral": lateral(request, True),
        },
    )


@administrador
@require_http_methods(["GET", "HEAD", "POST"])
def logos_permitidos(request):
    """Logos que no se ocultan aunque se pida anonimizar los logos (#170)."""
    if request.method == "POST":
        if pk := request.POST.get("quitar"):
            if LogoPermitido.objects.filter(pk=pk if pk.isdigit() else 0).delete()[0]:
                messages.success(request, _("Se ha quitado el logo."))
        else:
            nombre = " ".join(request.POST.get("nombre", "").split())[:100]
            fichero = request.FILES.get("imagen")
            try:
                if not nombre:
                    raise ValidationError(_("Escribe un nombre para reconocer el logo."))
                if fichero is None:
                    raise ValidationError(_("Elige una imagen."))
                if fichero.size > imagenes.MAXIMO_LOGO:
                    raise ValidationError(_("La imagen ocupa más de 2 MB."))
                huella, miniatura = imagenes.logo_permitido(fichero.read())
            except ValidationError as e:
                messages.error(request, e.messages[0])
                return redirect("logos_permitidos")
            LogoPermitido.objects.create(nombre=nombre, huella=huella, miniatura=miniatura, por=request.user)
            messages.success(request, _("Se ha añadido el logo."))
        registrar(Operacion.CAMBIAR_CONFIGURACION, request=request, parametros=["logos_permitidos"])
        return redirect("logos_permitidos")
    logos = [
        (logo, "data:image/png;base64," + base64.b64encode(logo.miniatura).decode())
        for logo in LogoPermitido.objects.all()
    ]
    return render(request, "parametros/logos.html", {"logos": logos, "lateral": lateral(request, True)})
