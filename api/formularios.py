import ipaddress
from datetime import timedelta

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from parametros.valores import leer


class NuevoToken(forms.Form):
    nombre = forms.CharField(
        label=_("Nombre"),
        max_length=100,
        help_text=_("Para reconocerlo: por ejemplo, la aplicación que lo usa."),
    )
    caduca = forms.DateField(label=_("Válido hasta"), widget=forms.DateInput(attrs={"type": "date"}))
    direcciones = forms.CharField(
        label=_("Direcciones IP permitidas"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_(
            "Una dirección o red por línea, como 10.0.0.0/24. Si se deja vacío, se admite cualquiera."
        ),
    )
    documentos_dia = forms.IntegerField(
        label=_("Documentos al día con este token"),
        min_value=0,
        initial=0,
        help_text=_("0: sin límite propio."),
    )
    documentos_mes = forms.IntegerField(
        label=_("Documentos al mes con este token"),
        min_value=0,
        initial=0,
        help_text=_("0: sin límite propio."),
    )

    def __init__(self, *args, usuario=None, **kw):
        super().__init__(*args, **kw)
        self.usuario = usuario
        self.maximo = leer("api").caducidad
        self.fields["caduca"].initial = timezone.localdate() + timedelta(days=min(90, self.maximo))
        self.fields["caduca"].help_text = _("Como mucho, %(n)s días desde hoy.") % {"n": self.maximo}

    def clean_nombre(self):
        nombre = " ".join(self.cleaned_data["nombre"].split())
        if self.usuario and self.usuario.tokens.filter(nombre=nombre).exists():
            raise forms.ValidationError(_("Ya tienes un token con este nombre."))
        return nombre

    def clean_caduca(self):
        caduca, hoy = self.cleaned_data["caduca"], timezone.localdate()
        if caduca <= hoy:
            raise forms.ValidationError(_("Debe ser posterior a hoy."))
        if caduca > hoy + timedelta(days=self.maximo):
            raise forms.ValidationError(_("Como mucho, %(n)s días desde hoy.") % {"n": self.maximo})
        return caduca

    def clean_direcciones(self):
        redes = []
        for linea in self.cleaned_data["direcciones"].split():
            try:
                redes.append(str(ipaddress.ip_network(linea, strict=False)))
            except ValueError:
                raise forms.ValidationError(
                    _("«%(valor)s» no es una dirección IP ni una red."), params={"valor": linea}
                ) from None
        return redes
