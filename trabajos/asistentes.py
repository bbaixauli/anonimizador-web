import uuid

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from catalogo import perfiles
from catalogo.infotipos import disponibles, todos
from catalogo.models import ListaExcepciones
from nucleo.asistente import Asistente, Paso
from nucleo.sondeo import sondeo
from parametros.valores import leer

from . import antivirus, consumo, subida
from .formularios import (
    OPCIONES_DE_SALIDA,
    ConfiguracionDocumento,
    ConfiguracionLote,
    Ficheros,
    FormaDeOcultar,
    QueOcultar,
    QueOcultarTexto,
    Texto,
)
from .models import Contenido, Documento, Trabajo


def es_uuid(valor: str) -> bool:
    try:
        uuid.UUID(valor)
    except ValueError:
        return False
    return True


PASOS_COMUNES = (
    Paso(
        "modo",
        _("Cómo ocultar los datos"),
        FormaDeOcultar,
        _(
            "Elige qué aparecerá en lugar de cada dato personal. Si anonimizas, no se podrá saber si dos datos "
            "ocultos son el mismo. Si pseudonimizas, cada dato se cambia siempre por el mismo seudónimo y se puede "
            "seguir quién es quién."
        ),
    ),
    Paso(
        "datos",
        _("Qué datos ocultar"),
        QueOcultar,
        _(
            "Marca los tipos de dato que se deben buscar y ocultar. Si hay palabras que no quieres ocultar "
            "aunque lo parezcan, añádelas como excepciones."
        ),
    ),
)
DATOS_DOCUMENTO = _(
    "Marca los tipos de dato que se deben buscar y ocultar, y elige cómo se genera el documento resultante. "
    "Si hay palabras que no quieres ocultar aunque lo parezcan, añádelas como excepciones."
)


def privado_de(usuario, datos: dict, elegibles: dict | None = None) -> dict:
    """Los tipos de dato y las excepciones elegidos, tal como se fijan en el trabajo o en un token de la API."""
    elegibles = elegibles if elegibles is not None else todos(usuario)
    listas = ListaExcepciones.objects.visibles(usuario).filter(pk__in=datos.get("listas", []))
    return {
        "infotipos": {c: elegibles[c] for c in datos["infotipos"]},
        "excepciones": [{"termino": e} for e in datos["excepciones"]]
        + [e for x in listas for e in x.excepciones()],
    }


class AsistenteTrabajo(Asistente):
    """Lo introducido se guarda cifrado en un trabajo sin enviar, que se crea al completar el primer paso."""

    tipo: Trabajo.Tipo
    vista: str
    resultado = _("Resultado")

    def dispatch(self, request, *args, pk=None, **kwargs):
        self.trabajo = None
        if pk:
            self.trabajo = get_object_or_404(Trabajo.objects.de(request.user), pk=pk, tipo=self.tipo)
            if self.trabajo.estado != Trabajo.Estado.BORRADOR:
                return redirect("trabajo", pk)
        return super().dispatch(request, *args, **kwargs)

    def opciones(self, paso, anteriores) -> dict:
        """Argumentos adicionales del formulario de un paso."""
        return {}

    def formulario(self, paso, datos=None, anteriores=None):
        if issubclass(paso.formulario, QueOcultar):
            listas = ListaExcepciones.objects.visibles(self.request.user)
            inicial = None
            if datos is None and (defecto := perfiles.por_defecto(self.request.user)):
                d = perfiles.para_el_asistente(defecto, self.request.user)
                inicial = {k: v[0] if k in ("perfil", "excepciones") else v for k, v in d.items()}
            return paso.formulario(
                datos,
                **self.opciones(paso, anteriores or {}),
                initial=inicial,
                disponibles=disponibles(self.request.user),
                listas=[
                    (str(x.pk), f"{x.nombre} ({_('global')})" if x.propietario_id is None else x.nombre)
                    for x in listas
                ],
            )
        return super().formulario(paso, datos, anteriores)

    def post(self, request, **kwargs):
        if "aplicar_perfil" in request.POST and issubclass(self.paso.formulario, QueOcultar):
            # Sustituye lo elegido en el paso por lo del perfil. Lo que se cambie después no modifica el perfil.
            elegido = request.POST.get("perfil")
            perfil = None
            if elegido:
                perfil = (
                    perfiles.visibles(request.user).filter(pk=elegido).first() if es_uuid(elegido) else None
                )
                if perfil is None:
                    raise Http404
            self.guardar(self.paso.clave, perfiles.para_el_asistente(perfil, request.user))
            return redirect(self.url(self.paso.clave))
        return super().post(request, **kwargs)

    def contexto(self) -> dict:
        if not issubclass(self.paso.formulario, QueOcultar):
            return {}
        guardado = self.guardado.get(self.paso.clave)
        if guardado:
            actual = (guardado.get("perfil") or [""])[0]
        else:
            actual = str(getattr(perfiles.por_defecto(self.request.user), "pk", ""))
        return {"perfiles": perfiles.visibles(self.request.user), "perfil_actual": actual}

    def leer(self) -> dict:
        return self.trabajo.abrir_privado().get("pasos", {}) if self.trabajo else {}

    def guardar(self, clave, datos) -> None:
        if not self.trabajo:
            self.trabajo = Trabajo.borrador(self.request.user, self.tipo)
        self.guardado = self.guardado | {clave: datos}
        self.trabajo.guardar_privado({"pasos": self.guardado})

    def url(self, clave) -> str:
        if not self.trabajo:
            return reverse(self.vista)
        return reverse(self.vista, args=[self.trabajo.pk, clave])

    def preparar(self, trabajo: Trabajo, limpios: dict[str, dict]) -> int:
        """Crea los documentos y devuelve cuántos son."""
        raise NotImplementedError

    def configuracion(self, limpios: dict[str, dict]) -> dict:
        """La configuración del trabajo, que no se cifra: no puede contener datos personales."""
        return limpios["modo"]["modo"]

    def completar(self, limpios):
        try:
            return self._completar(limpios)
        except consumo.LimiteSuperado as e:
            limites_superados(self.request, e.superados, bloqueo=True, trabajo=self.trabajo)
            return redirect(self.url(self.paso.clave))

    def _completar(self, limpios):
        datos, elegibles = limpios["datos"], todos(self.request.user)
        with transaction.atomic():
            t = (
                Trabajo.objects.select_for_update()
                .filter(pk=self.trabajo.pk, estado=Trabajo.Estado.BORRADOR)
                .first()
            )
            if t:  # si no, se ha pulsado el botón dos veces
                n = self.preparar(t, limpios)
                # Las excepciones pueden ser nombres de personas: no van en la configuración, que no se cifra.
                t.guardar_privado(privado_de(self.request.user, datos, elegibles))
                superados = t.enviar(self.configuracion(limpios))
                registrar(
                    Operacion.CREAR_TRABAJO, request=self.request, trabajo=t.pk, tipo=t.tipo, documentos=n
                )
                limites_superados(self.request, superados, bloqueo=False, trabajo=t)
        return redirect("trabajo", self.trabajo.pk)


class AsistenteTexto(AsistenteTrabajo):
    tipo = Trabajo.Tipo.TEXTO
    vista = "texto"
    pasos = (
        Paso(
            "contenido",
            _("Texto"),
            Texto,
            _(
                "Pega o escribe el texto que contiene los datos personales. Después eliges cómo y cuáles se ocultan."
            ),
        ),
        PASOS_COMUNES[0],
        Paso("datos", _("Qué datos ocultar"), QueOcultarTexto, PASOS_COMUNES[1].descripcion),
    )

    def opciones(self, paso, anteriores) -> dict:
        return {"revision": leer("proceso").revision} if paso.formulario is QueOcultarTexto else {}

    def configuracion(self, limpios):
        return super().configuracion(limpios) | {"revisar": limpios["datos"].get("revisar", False)}

    def preparar(self, trabajo, limpios):
        d = Documento.objects.create(trabajo=trabajo)
        d.guardar(Contenido.Tipo.ORIGINAL, limpios["contenido"]["texto"])
        return 1


class AsistenteDocumento(AsistenteTrabajo):
    """El PDF se valida y se guarda, cifrado, al completar el primer paso. Volver a él permite cambiarlo."""

    tipo = Trabajo.Tipo.DOCUMENTO
    vista = "documento"
    pasos = (
        Paso(
            "fichero",
            _("Documento"),
            Ficheros,
            _(
                "Sube el documento que quieres tratar: arrástralo a la zona de abajo o púlsala para elegirlo. "
                "Obtendrás una copia en el mismo formato con los datos personales ocultos."
            ),
        ),
        *PASOS_COMUNES[:1],
        Paso("datos", _("Qué datos ocultar"), ConfiguracionDocumento, DATOS_DOCUMENTO),
    )
    resultado = _("Proceso y descarga")

    def subidos(self) -> list[str]:
        return [d.nombre for d in self.documentos()]

    def documentos(self) -> list[Documento]:
        """Los documentos subidos, con su nombre. Mientras se comprueban, su estado es `VALIDANDO`."""
        if not self.trabajo:
            return []
        documentos = list(self.trabajo.documentos.all())
        for d in documentos:
            d.nombre = d.abrir(Contenido.Tipo.NOMBRE).decode()
        return documentos

    anadir = False  # los ficheros nuevos se añaden a los ya subidos, en vez de sustituirlos

    def opciones(self, paso, anteriores) -> dict:
        proceso = leer("proceso")
        revision = proceso.revision if self.tipo == Trabajo.Tipo.DOCUMENTO else "desactivada"
        vision = bool(leer("modelo").vision) and bool(settings.LITELLM_BASE_URL)
        return {"obligatorio": proceso.modo_seguro == "obligatorio", "revision": revision, "vision": vision}

    def ficheros(self, *datos) -> Ficheros:
        subidos = self.subidos()
        if self.anadir:
            return Ficheros(*datos, request=self.request, ya=len(subidos), subidos=subidos, anadir=True)
        return Ficheros(*datos, request=self.request, maximo=1, subidos=subidos)

    def formulario(self, paso, datos=None, anteriores=None):
        if paso.formulario is Ficheros:
            return self.ficheros(datos)
        return super().formulario(paso, datos, anteriores)

    def post(self, request, **kwargs):
        if self.paso.formulario is not Ficheros:
            return super().post(request, **kwargs)
        if "vaciar" in request.POST and self.trabajo:
            self.trabajo.documentos.all().delete()
            return redirect(self.url(self.paso.clave))
        if "quitar_rechazados" in request.POST and self.trabajo:
            self.trabajo.documentos.filter(estado=Documento.Estado.RECHAZADO).delete()
            return redirect(self.url(self.paso.clave))
        f = self.ficheros(request.POST, request.FILES)
        if not f.is_valid():
            return self._mostrar(f)
        if aceptados := f.cleaned_data["ficheros"]:
            with transaction.atomic():
                self.guardar(self.paso.clave, {"subido": ["1"]})
                if not self.anadir:
                    self.trabajo.documentos.all().delete()
                subida.guardar(self.trabajo, aceptados)
        if "anadir" in request.POST:  # para seguir añadiendo ficheros
            return redirect(self.url(self.paso.clave))
        return redirect(self.url(self.pasos[1].clave))

    def contexto(self) -> dict:
        documentos = self.documentos()
        estados = {d.estado for d in documentos}
        contexto = {
            "rechazados": [d for d in documentos if d.estado == Documento.Estado.RECHAZADO],
            "comprobando": sum(d.estado == Documento.Estado.VALIDANDO for d in documentos),
            "antivirus": antivirus.activo(),
            # También en los pasos siguientes: el aviso se actualiza solo cuando termina la comprobación (#183).
            "sondeo": sondeo(self.request, [(d.pk, d.estado) for d in documentos]),
            "sondear": Documento.Estado.VALIDANDO in estados,
        }
        if self.paso.formulario is Ficheros:
            contexto |= {"subidos": documentos, "anadir": self.anadir}
            return contexto
        return super().contexto() | contexto | {"primer_paso": self.url(self.pasos[0].clave)}

    def completar(self, limpios):
        if self.trabajo.documentos.filter(estado=Documento.Estado.RECHAZADO).exists():
            messages.error(
                self.request,
                _("Algún fichero no se admite. Quítalo o sustitúyelo antes de enviar el trabajo."),
            )
            return redirect(self.url(self.pasos[0].clave))
        return super().completar(limpios)

    def preparar(self, trabajo, limpios):
        return trabajo.documentos.count()

    def configuracion(self, limpios):
        datos = limpios["datos"]
        salida = {k: datos[k] for k in OPCIONES_DE_SALIDA}
        return super().configuracion(limpios) | {"salida": salida, "revisar": datos.get("revisar", False)}


class AsistenteLote(AsistenteDocumento):
    """Varios PDF con la misma configuración. Cada uno se procesa por separado: si uno falla, los demás siguen."""

    tipo = Trabajo.Tipo.LOTE
    vista = "lote"
    pasos = (
        Paso(
            "fichero",
            _("Documentos"),
            Ficheros,
            _(
                "Sube todos los documentos que quieres tratar con la misma configuración: arrástralos a la zona "
                "de abajo o púlsala para elegirlos. Al terminar podrás descargarlos juntos en un ZIP."
            ),
        ),
        *PASOS_COMUNES[:1],
        Paso("datos", _("Qué datos ocultar"), ConfiguracionLote, DATOS_DOCUMENTO),
    )
    anadir = True

    def opciones(self, paso, anteriores) -> dict:
        procedimiento = anteriores.get("modo", {}).get("modo", {}).get("procedimiento")
        return super().opciones(paso, anteriores) | {"pseudonimizar": procedimiento == "pseudonimizar"}

    def configuracion(self, limpios):
        return super().configuracion(limpios) | {"coherente": limpios["datos"].get("coherente", True)}


ASISTENTES = {
    Trabajo.Tipo.TEXTO: AsistenteTexto,
    Trabajo.Tipo.DOCUMENTO: AsistenteDocumento,
    Trabajo.Tipo.LOTE: AsistenteLote,
}


FIJAS = ("modelo", "lectura", "proceso", "retencion")  # secciones que se vuelven a leer al enviar


def limites_superados(request, superados, *, bloqueo: bool, trabajo: Trabajo | None) -> None:
    """Avisa de los límites de uso superados y lo deja en la auditoría."""
    if not superados:
        return
    registrar(
        Operacion.SUPERAR_LIMITE,
        Resultado.RECHAZADO if bloqueo else Resultado.CORRECTO,
        request=request,
        trabajo=trabajo.pk if trabajo else None,
        limites=[s.clave for s in superados],
    )
    for s in superados:
        if bloqueo:
            messages.error(request, format_lazy("{} {}", s.mensaje, _("El trabajo no se ha enviado.")))
        else:
            messages.warning(request, s.mensaje)


def repetir_lote(anterior: Trabajo, aceptados: list, request) -> Trabajo:
    """Crea y envía un lote con la configuración de `anterior` y los ficheros ya validados.

    Lanza `consumo.LimiteSuperado` si se bloquea por un límite de uso: entonces no se crea nada."""
    with transaction.atomic():
        t = Trabajo.borrador(request.user, Trabajo.Tipo.LOTE)
        subida.guardar(t, aceptados)
        privado = anterior.abrir_privado()
        t.guardar_privado({"infotipos": privado["infotipos"], "excepciones": privado["excepciones"]})
        superados = t.enviar({k: v for k, v in anterior.configuracion.items() if k not in FIJAS})
        registrar(
            Operacion.CREAR_TRABAJO, request=request, trabajo=t.pk, tipo=t.tipo, documentos=len(aceptados)
        )
    limites_superados(request, superados, bloqueo=False, trabajo=t)
    return t
