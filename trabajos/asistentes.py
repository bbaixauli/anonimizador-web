from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from auditoria.models import Operacion
from auditoria.registro import registrar
from catalogo.infotipos import disponibles, todos
from catalogo.models import ListaExcepciones
from nucleo.asistente import Asistente, Paso

from .formularios import FormaDeOcultar, QueOcultar, Texto
from .models import Contenido, Documento, Trabajo

PASOS_COMUNES = (
    Paso("modo", _("Cómo ocultar los datos"), FormaDeOcultar),
    Paso("datos", _("Qué datos ocultar"), QueOcultar),
)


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

    def formulario(self, paso, datos=None, anteriores=None):
        if paso.formulario is QueOcultar:
            listas = ListaExcepciones.objects.visibles(self.request.user)
            return QueOcultar(
                datos,
                disponibles=disponibles(self.request.user),
                listas=[
                    (str(x.pk), f"{x.nombre} ({_('global')})" if x.propietario_id is None else x.nombre)
                    for x in listas
                ],
            )
        return super().formulario(paso, datos, anteriores)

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

    def completar(self, limpios):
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
                t.guardar_privado(
                    {
                        "infotipos": {c: elegibles[c] for c in datos["infotipos"]},
                        "excepciones": [{"termino": e} for e in datos["excepciones"]]
                        + [
                            e
                            for x in ListaExcepciones.objects.visibles(self.request.user).filter(
                                pk__in=datos.get("listas", [])
                            )
                            for e in x.excepciones()
                        ],
                    }
                )
                t.enviar(limpios["modo"]["modo"])
                registrar(
                    Operacion.CREAR_TRABAJO, request=self.request, trabajo=t.pk, tipo=t.tipo, documentos=n
                )
        return redirect("trabajo", self.trabajo.pk)


class AsistenteTexto(AsistenteTrabajo):
    tipo = Trabajo.Tipo.TEXTO
    vista = "texto"
    pasos = (Paso("contenido", _("Texto"), Texto), *PASOS_COMUNES)

    def preparar(self, trabajo, limpios):
        d = Documento.objects.create(trabajo=trabajo)
        d.guardar(Contenido.Tipo.ORIGINAL, limpios["contenido"]["texto"])
        return 1
