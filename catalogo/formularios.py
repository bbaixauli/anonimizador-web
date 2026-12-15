from django import forms
from django.utils.translation import gettext_lazy as _

from motor.propios import ErrorPatron, Propio, formato_a_patron
from motor.sustitucion import ETIQUETAS

from .models import InfotipoPropio


def _lineas(texto: str) -> list[str]:
    return list(dict.fromkeys(x for x in (" ".join(linea.split()) for linea in texto.splitlines()) if x))


def _area(filas=3):
    return forms.Textarea(attrs={"rows": filas, "spellcheck": "false"})


class FormularioInfotipo(forms.Form):
    nombre = forms.CharField(
        label=_("Nombre"), max_length=100, help_text=_("Por ejemplo, «Número de expediente».")
    )
    etiqueta = forms.RegexField(
        label=_("Etiqueta"),
        regex=r"^[A-Z][A-Z0-9]{1,11}$",
        max_length=12,
        help_text=_("Aparece en el resultado al tokenizar, como [EXP]. Mayúsculas y cifras, hasta 12."),
        error_messages={"invalid": _("Usa solo mayúsculas sin tildes y cifras, empezando por una letra.")},
    )
    formatos = forms.CharField(
        label=_("Formatos"),
        required=False,
        widget=_area(),
        max_length=5000,
        help_text=_("Uno por línea. # es una cifra, @ una letra y ? una letra o una cifra: EXP/####/######."),
    )
    patrones = forms.CharField(
        label=_("Expresiones regulares"),
        required=False,
        widget=_area(),
        max_length=5000,
        help_text=_("Opcional, para casos que no cubren los formatos. Una por línea."),
    )
    terminos = forms.CharField(
        label=_("Lista de términos"),
        required=False,
        widget=_area(5),
        max_length=200_000,
        help_text=_("Uno por línea. Se buscan sin distinguir mayúsculas ni tildes."),
    )
    descripcion = forms.CharField(
        label=_("Descripción para el modelo de lenguaje"),
        required=False,
        max_length=300,
        help_text=_("Para datos sin un formato fijo. Por ejemplo, «número de una póliza de seguro»."),
    )
    contexto = forms.CharField(
        label=_("Palabras de contexto"),
        required=False,
        widget=_area(),
        max_length=2000,
        help_text=_(
            "Una por línea. Si indicas alguna, los formatos, expresiones y términos solo se detectan cuando "
            "una de ellas aparece justo antes."
        ),
    )
    ejemplos = forms.CharField(
        label=_("Ejemplos"),
        required=False,
        widget=_area(),
        max_length=2000,
        help_text=_("Uno por línea. Se comprueba que se detectan y ayudan al modelo de lenguaje."),
    )
    activo = forms.BooleanField(label=_("Ofrecerlo en los asistentes"), required=False, initial=True)
    prueba = forms.CharField(
        label=_("Texto de prueba"),
        required=False,
        widget=_area(5),
        max_length=3000,
        help_text=_("No se guarda. Pulsa «Probar» para ver qué se detecta."),
    )

    def __init__(self, *args, existentes=None, actual=None, **kw):
        """`existentes`: los infotipos propios con los que no puede coincidir el nombre ni la etiqueta."""
        super().__init__(*args, **kw)
        self.existentes = (existentes or InfotipoPropio.objects.none()).exclude(
            pk=getattr(actual, "pk", None)
        )

    def clean_nombre(self):
        nombre = self.cleaned_data["nombre"].strip()
        if self.existentes.filter(nombre__iexact=nombre).exists():
            raise forms.ValidationError(_("Ya hay un tipo de dato con este nombre."))
        return nombre

    def clean_etiqueta(self):
        etiqueta = self.cleaned_data["etiqueta"]
        if etiqueta in ETIQUETAS.values() or self.existentes.filter(etiqueta=etiqueta).exists():
            raise forms.ValidationError(_("Ya la usa otro tipo de dato."))
        return etiqueta

    def clean_formatos(self):
        return _lineas(self.cleaned_data["formatos"])

    def clean_patrones(self):
        patrones = [x.strip() for x in self.cleaned_data["patrones"].splitlines() if x.strip()]
        for p in patrones:
            try:
                Propio("X", (p,)).compilar()
            except ErrorPatron as e:
                raise forms.ValidationError(
                    _("La expresión «%(p)s» no es válida: %(e)s."), params={"p": p[:60], "e": e}
                ) from None
        return patrones

    def clean_terminos(self):
        terminos = _lineas(self.cleaned_data["terminos"])
        if len(terminos) > 2000:
            raise forms.ValidationError(_("Como máximo, 2.000 términos."))
        if cortos := [t for t in terminos if len(t) < 3]:
            raise forms.ValidationError(
                _("Los términos deben tener al menos tres caracteres: %(t)s."),
                params={"t": ", ".join(cortos[:5])},
            )
        return terminos

    def clean_contexto(self):
        return _lineas(self.cleaned_data["contexto"])

    def clean_ejemplos(self):
        return _lineas(self.cleaned_data["ejemplos"])

    def propio(self) -> Propio:
        d = self.cleaned_data
        patrones = [formato_a_patron(f) for f in d.get("formatos", [])] + d.get("patrones", [])
        return Propio("PRUEBA", tuple(patrones), tuple(d.get("terminos", [])))

    def clean(self):
        d = super().clean()
        if self.errors:
            return d
        if not (d["formatos"] or d["patrones"] or d["terminos"] or d["descripcion"]):
            raise forms.ValidationError(
                _(
                    "Indica cómo se reconoce: un formato, una expresión, una lista de términos o una descripción."
                )
            )
        if d["formatos"] or d["patrones"] or d["terminos"]:
            # Sin el contexto: el ejemplo aparece solo.
            no = [
                e
                for e in d["ejemplos"]
                if not any(x.inicio == 0 and x.fin == len(e) for x in self.propio().detectar(e, 2))
            ]
            if no and not d["descripcion"]:
                self.add_error("ejemplos", _("No se detectan: %(e)s.") % {"e": ", ".join(no[:5])})
        return d

    def definicion(self) -> dict:
        d = self.cleaned_data
        return {
            k: d[k] for k in ("formatos", "patrones", "terminos", "descripcion", "contexto", "ejemplos")
        } | {
            "patrones": [formato_a_patron(f) for f in d["formatos"]] + d["patrones"],
            "expresiones": d["patrones"],
        }

    @staticmethod
    def iniciales(infotipo: InfotipoPropio) -> dict:
        d = infotipo.abrir()
        return {
            "nombre": infotipo.nombre,
            "etiqueta": infotipo.etiqueta,
            "activo": infotipo.activo,
            "descripcion": d.get("descripcion", ""),
            "patrones": "\n".join(d.get("expresiones", [])),
        } | {k: "\n".join(d.get(k, [])) for k in ("formatos", "terminos", "contexto", "ejemplos")}
