"""Pasos comunes a los asistentes de texto y de documentos."""

from django import forms
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext_lazy

from motor.sustitucion import MODOS, Modo, Procedimiento
from parametros.valores import leer

from .subida import Rechazo, validar


class Texto(forms.Form):
    texto = forms.CharField(
        label=_("Texto"),
        strip=False,
        widget=forms.Textarea(attrs={"rows": 14, "spellcheck": "false", "autocomplete": "off"}),
    )

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        maximo = leer("documentos").caracteres
        campo = self.fields["texto"]
        campo.max_length = maximo
        campo.help_text = _("Pega o escribe el contenido. Máximo: %(n)s caracteres.") % {
            "n": f"{maximo:,}".replace(",", ".")
        }

    def clean_texto(self):
        # Los navegadores envían cada salto de línea como dos caracteres.
        texto = self.cleaned_data["texto"].replace("\r\n", "\n").replace("\r", "\n")
        if not texto.strip():
            raise forms.ValidationError(_("Escribe algún texto."), code="required")
        maximo = self.fields["texto"].max_length
        if len(texto) > maximo:
            raise forms.ValidationError(
                ngettext_lazy("Sobra %(n)s carácter.", "Sobran %(n)s caracteres.", "n"),
                code="max_length",
                params={"n": len(texto) - maximo},
            )
        return texto


# Cada opción es una combinación válida: no se pueden elegir dos que no encajen.
_OPCIONES = {
    (Procedimiento.ANONIMIZAR, Modo.ENMASCARAR, "asteriscos"): _("Ocultar con asteriscos: *****"),
    (Procedimiento.ANONIMIZAR, Modo.ENMASCARAR, "barra"): _("Tachar con una barra negra: █████"),
    (Procedimiento.ANONIMIZAR, Modo.TOKENIZAR, ""): _("Indicar el tipo de dato: [PER], [DNI]"),
    (Procedimiento.ANONIMIZAR, Modo.SUSTITUIR, ""): _(
        "Poner datos ficticios: cada aparición recibe uno distinto"
    ),
    (Procedimiento.PSEUDONIMIZAR, Modo.TOKENIZAR, ""): _(
        "Indicar el tipo de dato y un número: [PER_1], [PER_2]"
    ),
    (Procedimiento.PSEUDONIMIZAR, Modo.SUSTITUIR, ""): _(
        "Poner datos ficticios: siempre el mismo para cada dato"
    ),
}
_GRUPOS = {
    Procedimiento.ANONIMIZAR: _("Anonimizar: no se puede saber si dos datos ocultos son el mismo"),
    Procedimiento.PSEUDONIMIZAR: _("Pseudonimizar: cada dato se reemplaza siempre por el mismo seudónimo"),
}


def _clave(opcion: tuple) -> str:
    return ":".join(opcion).rstrip(":")


class FormaDeOcultar(forms.Form):
    modo = forms.ChoiceField(
        label=_("Forma de ocultar los datos"),
        widget=forms.RadioSelect,
        choices=[(_GRUPOS[p], [(_clave(o), t) for o, t in _OPCIONES.items() if o[0] == p]) for p in MODOS],
        error_messages={"required": _("Elige una forma de ocultar los datos.")},
        help_text=_("Un texto pseudonimizado sigue conteniendo datos personales a efectos del RGPD."),
    )

    def clean_modo(self) -> dict:
        procedimiento, modo, mascara = next(o for o in _OPCIONES if _clave(o) == self.cleaned_data["modo"])
        return {"procedimiento": procedimiento, "modo": modo, "mascara": mascara or "asteriscos"}


class Salida(forms.Form):
    """Cómo se genera el PDF resultante. El modo seguro puede ser obligatorio por decisión del administrador."""

    modo_seguro = forms.BooleanField(
        label=_("Modo seguro: convertir las páginas en imágenes"),
        required=False,
        help_text=_(
            "Reduce al mínimo los restos ocultos. Se pierde calidad y el documento deja de ser accesible con un "
            "lector de pantalla. Recomendado si la limpieza normal falla."
        ),
    )
    capa_texto = forms.BooleanField(
        label=_("Añadir una capa de texto para buscar y seleccionar"),
        required=False,
        initial=True,
        help_text=_("Solo en modo seguro. Se genera con el texto ya tratado."),
    )
    conservar_codigos = forms.BooleanField(
        label=_("Conservar los códigos QR y de barras"),
        required=False,
        help_text=_("Por defecto se tapan: pueden contener datos personales que no se ven a simple vista."),
    )

    def __init__(self, *args, obligatorio: bool = False, **kw):
        super().__init__(*args, **kw)
        self.obligatorio = obligatorio
        if obligatorio:
            campo = self.fields["modo_seguro"]
            campo.initial, campo.disabled = True, True
            campo.help_text = _("Obligatorio por decisión de la administración de la aplicación.")

    def clean(self):
        datos = super().clean()
        if self.obligatorio:
            datos["modo_seguro"] = True
        if not datos.get("modo_seguro"):
            datos["capa_texto"] = False
        return datos


class QueOcultar(forms.Form):
    # El perfil del que se partió, para mostrarlo al volver al paso. Lo que cuenta son los demás campos.
    perfil = forms.CharField(required=False, widget=forms.HiddenInput)
    infotipos = forms.MultipleChoiceField(
        label=_("Datos que se deben ocultar"),
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": _("Elige al menos un tipo de dato.")},
    )
    listas = forms.MultipleChoiceField(
        label=_("Listas de excepciones"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=_("Sus términos no se ocultarán."),
    )
    excepciones = forms.CharField(
        label=_("Otras excepciones"),
        required=False,
        max_length=20_000,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text=_(
            "Palabras o expresiones que no se deben ocultar, una por línea. Solo se aplican si coinciden con el "
            "dato completo, sin distinguir mayúsculas ni tildes."
        ),
    )

    def __init__(self, *args, disponibles: list[tuple[str, dict[str, dict]]], listas=(), **kw):
        """`listas`: las listas de excepciones que se pueden elegir, como pares de identificador y nombre."""
        super().__init__(*args, **kw)
        if listas:
            self.fields["listas"].choices = listas
        else:
            del self.fields["listas"]
        campo = self.fields["infotipos"]
        campo.choices = [
            (g, [(c, d["nombre"]) for c, d in infotipos.items()]) for g, infotipos in disponibles
        ]
        campo.initial = [c for _g, infotipos in disponibles for c in infotipos]

    def clean_excepciones(self) -> list[str]:
        lineas = (" ".join(x.split()) for x in self.cleaned_data["excepciones"].splitlines())
        return list(dict.fromkeys(x for x in lineas if x))


class VariosFicheros(forms.ClearableFileInput):
    allow_multiple_selected = True


class CampoFicheros(forms.FileField):
    widget = VariosFicheros

    def clean(self, data, initial=None):
        uno = super().clean
        if isinstance(data, list | tuple):
            return [uno(d, initial) for d in data if d] or uno(None, initial) or []
        return [uno(data, initial)] if data else uno(None, initial) or []


class Ficheros(forms.Form):
    """Subida de documentos. Cada fichero se valida por su contenido: ver `trabajos.subida`."""

    ficheros = CampoFicheros(
        label=_("Documentos PDF"),
        widget=VariosFicheros(attrs={"accept": "application/pdf,.pdf"}),
        error_messages={"required": _("Elige al menos un documento.")},
    )

    def __init__(self, *args, request=None, ya: int = 0, **kw):
        """`ya`: documentos que ya tiene el trabajo, que cuentan para el máximo por lote."""
        super().__init__(*args, **kw)
        self.request, self.ya = request, ya
        documentos = leer("documentos")
        self.fields["ficheros"].help_text = _(
            "Hasta %(n)s documentos de %(mb)s MB y %(paginas)s páginas como mucho cada uno."
        ) % {"n": documentos.ficheros, "mb": documentos.tamano, "paginas": documentos.paginas}

    def clean_ficheros(self):
        ficheros, maximo = self.cleaned_data["ficheros"], leer("documentos").ficheros
        if self.ya + len(ficheros) > maximo:
            raise forms.ValidationError(
                ngettext_lazy(
                    "Se admite %(n)s documento por trabajo.",
                    "Se admiten %(n)s documentos por trabajo.",
                    maximo,
                )
                % {"n": maximo}
            )
        aceptados, errores = [], []
        for f in ficheros:
            try:
                aceptados.append(validar(f, self.request))
            except Rechazo as r:
                errores.append(
                    forms.ValidationError(
                        "«%(nombre)s» %(motivo)s", params={"nombre": f.name, "motivo": r.mensaje}
                    )
                )
        if errores:
            raise forms.ValidationError(errores)
        return aceptados
