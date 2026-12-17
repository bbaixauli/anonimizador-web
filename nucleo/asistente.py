"""Asistente por pasos. Cada paso tiene su URL y funciona igual sin JavaScript."""

from dataclasses import dataclass

from django import forms
from django.http import Http404, QueryDict
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views import View


@dataclass(frozen=True)
class Paso:
    clave: str
    titulo: str
    formulario: type[forms.Form]
    descripcion: str = ""  # qué se decide en el paso, para quien no conoce la aplicación


def estados(titulos: list[str], actual: int) -> list[dict]:
    return [
        {"titulo": t, "estado": "hecho" if i < actual else "actual" if i == actual else "pendiente"}
        for i, t in enumerate(titulos)
    ]


class Asistente(View):
    """Las subclases deciden dónde se guarda lo introducido, que puede contener datos personales."""

    pasos: tuple[Paso, ...] = ()
    plantilla = "asistente/paso.html"
    boton_final = _("Procesar")
    resultado = ""  # título de la página a la que se llega al terminar, si se cuenta como un paso más

    def leer(self) -> dict[str, dict[str, list[str]]]:
        """Lo enviado en cada paso visitado, sin validar."""
        raise NotImplementedError

    def guardar(self, clave: str, datos: dict[str, list[str]]) -> None:
        raise NotImplementedError

    def url(self, clave: str) -> str:
        raise NotImplementedError

    def completar(self, limpios: dict[str, dict]):
        """Se llama con todos los pasos validados."""
        raise NotImplementedError

    def formulario(self, paso: Paso, datos=None, anteriores: dict[str, dict] | None = None) -> forms.Form:
        """Formulario del paso. `anteriores` contiene lo ya validado, por si de ello dependen las opciones."""
        return paso.formulario(datos)

    def dispatch(self, request, *args, paso: str, **kwargs):
        self.numero = next((i for i, p in enumerate(self.pasos) if p.clave == paso), None)
        if self.numero is None:
            raise Http404
        self.paso = self.pasos[self.numero]
        self.guardado = self.leer()
        self.anteriores, incompleto = self._validar(self.pasos[: self.numero])
        if incompleto:
            return redirect(self.url(incompleto.clave))
        return super().dispatch(request, *args, **kwargs)

    def _validar(self, pasos) -> tuple[dict[str, dict], Paso | None]:
        """Datos limpios de los pasos y el primero que no sea válido: un cambio puede invalidar los siguientes."""
        limpios = {}
        for p in pasos:
            if p.clave not in self.guardado:
                return limpios, p
            f = self.formulario(p, self._enlazar(self.guardado[p.clave]), limpios)
            if not f.is_valid():
                return limpios, p
            limpios[p.clave] = f.cleaned_data
        return limpios, None

    @staticmethod
    def _enlazar(datos: dict[str, list[str]]) -> QueryDict:
        q = QueryDict(mutable=True)
        for k, valores in datos.items():
            q.setlist(k, valores)
        return q

    def get(self, request, **kwargs):
        datos = self.guardado.get(self.paso.clave)
        return self._mostrar(
            self.formulario(self.paso, self._enlazar(datos) if datos else None, self.anteriores)
        )

    def post(self, request, **kwargs):
        datos = {k: v for k, v in request.POST.lists() if k not in ("csrfmiddlewaretoken", "atras")}
        self.guardar(self.paso.clave, datos)
        if "atras" in request.POST and self.numero:
            return redirect(self.url(self.pasos[self.numero - 1].clave))
        f = self.formulario(self.paso, self._enlazar(datos), self.anteriores)
        if not f.is_valid():
            return self._mostrar(f)
        if self.numero + 1 < len(self.pasos):
            return redirect(self.url(self.pasos[self.numero + 1].clave))
        return self.completar(self.anteriores | {self.paso.clave: f.cleaned_data})

    def contexto(self) -> dict:
        return {}

    def _mostrar(self, formulario):
        titulos = [p.titulo for p in self.pasos] + ([self.resultado] if self.resultado else [])
        return render(
            self.request,
            self.plantilla,
            {
                "form": formulario,
                "paso": self.paso,
                "numero": self.numero + 1,
                "pasos": estados(titulos, self.numero),
                "ultimo": self.numero + 1 == len(self.pasos),
                "boton_final": self.boton_final,
            }
            | self.contexto(),
        )
