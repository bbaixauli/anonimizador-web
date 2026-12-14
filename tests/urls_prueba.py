"""URL de la aplicación más un asistente de ejemplo, para probar el componente sin depender de ninguno real."""

from django import forms
from django.contrib.auth.decorators import permission_required
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path, reverse

from configuracion.urls import urlpatterns as propias
from nucleo.asistente import Asistente, Paso


class Contenido(forms.Form):
    texto = forms.CharField(label="Texto", widget=forms.Textarea, max_length=50, help_text="Hasta 50 letras.")


class Opciones(forms.Form):
    procedimiento = forms.ChoiceField(
        label="Procedimiento", widget=forms.RadioSelect, choices=[("a", "Anonimizar"), ("p", "Pseudonimizar")]
    )


class Modo(forms.Form):
    modo = forms.ChoiceField(label="Modo")
    seguro = forms.BooleanField(label="Modo seguro", required=False, help_text="Convierte las páginas.")

    def __init__(self, *args, procedimiento, **kw):
        super().__init__(*args, **kw)
        self.fields["modo"].choices = [("e", "Enmascarar"), ("t", "Tokenizar")][procedimiento == "p" :]


class Confirmar(forms.Form):
    tipos = forms.MultipleChoiceField(
        label="Infotipos", widget=forms.CheckboxSelectMultiple, choices=[("P", "Personas"), ("D", "DNI")]
    )


class Ejemplo(Asistente):
    pasos = (
        Paso("contenido", "Contenido", Contenido),
        Paso("procedimiento", "Procedimiento", Opciones),
        Paso("modo", "Modo", Modo),
        Paso("infotipos", "Infotipos", Confirmar),
    )

    def leer(self):
        return self.request.session.get("ejemplo", {})

    def guardar(self, clave, datos):
        self.request.session["ejemplo"] = self.leer() | {clave: datos}

    def url(self, clave):
        return reverse("ejemplo", args=[clave])

    def formulario(self, paso, datos=None, anteriores=None):
        if paso.clave == "modo":
            return Modo(datos, procedimiento=anteriores["procedimiento"]["procedimiento"])
        return super().formulario(paso, datos, anteriores)

    def completar(self, limpios):
        return render(self.request, "404.html", {"limpios": limpios})


def fallo(request):
    raise RuntimeError


urlpatterns = [
    *propias,
    path("ejemplo/<str:paso>/", Ejemplo.as_view(), name="ejemplo"),
    path("fallo/", fallo),
    path("prohibido/", permission_required("x.y", raise_exception=True)(lambda _: HttpResponse())),
]
