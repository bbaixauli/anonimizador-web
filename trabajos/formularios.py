"""Pasos comunes a los asistentes de texto y de documentos."""

from django import forms
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext_lazy

from motor.formatos import ACEPTA
from motor.sustitucion import MODOS, Modo, Procedimiento
from parametros.valores import leer

from .subida import Rechazo, recibir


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


# Las opciones del resultado que se guardan en la configuración del trabajo, con su valor si no se eligieron.
OPCIONES_DE_SALIDA = {
    "modo_seguro": False,
    "capa_texto": False,
    "conservar_codigos": False,
    "anonimizar_firmas": False,
    "anonimizar_logos": False,
    "anonimizar_sellos": False,
}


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
    anonimizar_firmas = forms.BooleanField(
        label=_("Anonimizar las firmas"),
        required=False,
        help_text=_(
            "Tapa en negro los recuadros de las firmas electrónicas y las imágenes de firmas manuscritas."
        ),
    )
    anonimizar_logos = forms.BooleanField(
        label=_("Anonimizar los logos"),
        required=False,
        help_text=_("Tapa en negro los logotipos y escudos, salvo los permitidos por la administración."),
    )
    anonimizar_sellos = forms.BooleanField(
        label=_("Anonimizar los sellos"),
        required=False,
        help_text=_("Tapa en negro los sellos de registro, de entrada o de empresa."),
    )

    def __init__(self, *args, obligatorio: bool = False, vision: bool = True, **kw):
        """`vision`: hay un modelo con visión para reconocer las imágenes de firmas, logos y sellos."""
        super().__init__(*args, **kw)
        self.obligatorio = obligatorio
        if not vision:
            sin_modelo = _("No disponible: la aplicación no tiene configurado el modelo con visión.")
            for campo in ("anonimizar_logos", "anonimizar_sellos"):
                self.fields[campo].disabled = True
                self.fields[campo].help_text = sin_modelo
            self.fields["anonimizar_firmas"].help_text = _(
                "Tapa en negro los recuadros de las firmas electrónicas. Las imágenes de firmas manuscritas "
                "no se reconocen: la aplicación no tiene configurado el modelo con visión."
            )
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
        widget=forms.Textarea(attrs={"rows": 3}),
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

    def secciones(self) -> list[dict]:
        """El formulario en secciones plegables (#172): qué se oculta, las excepciones y el resto de opciones.

        Cada una lleva un resumen de lo elegido, que se ve aunque esté plegada. Solo las excepciones empiezan
        plegadas, salvo que tengan un error. `app.js` recuerda en el navegador cómo las deja cada persona y
        actualiza el resumen al cambiar algo; el formato va en la sección para que use los mismos textos.
        """
        propios = {"perfil", "infotipos", "listas", "excepciones"}
        total = sum(len(opciones) for _grupo, opciones in self.fields["infotipos"].choices)
        formato = str(_("Marcados: {n} de {total}"))
        datos = {
            "clave": "datos",
            "titulo": _("Datos que se deben ocultar"),
            "campos": [self["infotipos"]],
            "formato": formato,
            "resumen": formato.format(n=len(self["infotipos"].value() or []), total=total),
        }
        listas = len(self["listas"].value() or []) if "listas" in self.fields else 0
        valor = self["excepciones"].value() or ""
        terminos = len([x for x in (valor if isinstance(valor, list) else valor.splitlines()) if x.strip()])
        formato, vacio = str(_("Listas: {listas} · Términos: {terminos}")), str(_("Ninguna"))
        excepciones = {
            "clave": "excepciones",
            "titulo": _("Excepciones"),
            "campos": [self[n] for n in ("listas", "excepciones") if n in self.fields],
            "formato": formato,
            "vacio": vacio,
            "resumen": formato.format(listas=listas, terminos=terminos) if listas or terminos else vacio,
            "plegada": True,
        }
        resto = [c for c in self.visible_fields() if c.name not in propios]
        salida = [datos, excepciones]
        if resto:
            marcadas = [
                str(c.label).split(":")[0]
                for c in resto
                if isinstance(c.field, forms.BooleanField) and c.value()
            ]
            formato, vacio = str(_("Marcadas: {lista}")), str(_("Ninguna marcada"))
            salida.append(
                {
                    "clave": "opciones",
                    "titulo": _("Opciones del resultado") if "modo_seguro" in self.fields else _("Opciones"),
                    "campos": resto,
                    "formato": formato,
                    "vacio": vacio,
                    "resumen": formato.format(lista=", ".join(marcadas)) if marcadas else vacio,
                }
            )
        for seccion in salida:
            seccion["error"] = any(c.errors for c in seccion["campos"])
            seccion["abierta"] = seccion["error"] or not seccion.get("plegada")
        return salida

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
        label=_("Documentos"),
        widget=VariosFicheros(attrs={"accept": ACEPTA}),
        error_messages={"required": _("Elige al menos un documento.")},
    )

    def __init__(
        self, *args, request=None, ya: int = 0, maximo: int | None = None, subidos=(), anadir=False, **kw
    ):
        """`ya`: documentos que ya tiene el trabajo, que cuentan para el máximo por lote.

        `maximo`: documentos por trabajo; por defecto, el máximo por lote. `subidos`: nombres de los que ya se
        han subido en un paso anterior. Si hay alguno, no hace falta elegir otro. Los nuevos sustituyen a los
        subidos o, con `anadir`, se añaden a ellos.
        """
        super().__init__(*args, **kw)
        documentos = leer("documentos")
        self.request, self.ya = request, ya
        self.maximo = maximo or documentos.ficheros
        campo = self.fields["ficheros"]
        if self.maximo == 1:
            campo.label = _("Documento")
            campo.widget = forms.FileInput(attrs={"accept": ACEPTA})
            campo.help_text = _(
                "PDF, Word, PowerPoint, Excel, TXT, CSV, Markdown, JPG, PNG o TIFF, de %(mb)s MB y %(paginas)s páginas como mucho."
            ) % {
                "mb": documentos.tamano,
                "paginas": documentos.paginas,
            }
        else:
            campo.help_text = _(
                "Hasta %(n)s documentos PDF, Word, PowerPoint, Excel, TXT, CSV, Markdown, JPG, PNG o TIFF, de "
                "%(mb)s MB y %(paginas)s páginas como mucho cada uno."
            ) % {"n": self.maximo, "mb": documentos.tamano, "paginas": documentos.paginas}
        if subidos and anadir:
            campo.required = False
            campo.help_text = format_lazy(
                "{} {}",
                ngettext_lazy(
                    "Ya has subido %(n)s documento. Los que elijas se añaden.",
                    "Ya has subido %(n)s documentos. Los que elijas se añaden.",
                    len(subidos),
                )
                % {"n": len(subidos)},
                campo.help_text,
            )
        elif subidos:
            campo.required = False
            campo.help_text = format_lazy(
                "{} {}",
                ngettext_lazy(
                    "Ya has subido «%(nombres)s». Si eliges otro, lo sustituye.",
                    "Ya has subido «%(nombres)s». Si eliges otros, los sustituyen.",
                    len(subidos),
                )
                % {"nombres": "», «".join(subidos)},
                campo.help_text,
            )

    def clean_ficheros(self):
        ficheros, maximo = self.cleaned_data["ficheros"], self.maximo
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
                aceptados.append(recibir(f, self.request))
            except Rechazo as r:
                errores.append(
                    forms.ValidationError(
                        "«%(nombre)s» %(motivo)s", params={"nombre": f.name, "motivo": r.mensaje}
                    )
                )
        if errores:
            raise forms.ValidationError(errores)
        return aceptados


class ConRevision(forms.Form):
    """Si se revisan las detecciones antes de generar el resultado, según la configuración."""

    revisar = forms.BooleanField(
        label=_("Revisar lo detectado antes de generar el resultado"),
        required=False,
        help_text=_("Verás cada dato detectado y podrás decidir cuáles se ocultan y de qué tipo son."),
    )

    def __init__(self, *args, revision: str = "desactivada", **kw):
        super().__init__(*args, **kw)
        self.revision = revision
        if revision == "desactivada":
            del self.fields["revisar"]
        elif revision == "obligatoria":
            campo = self.fields["revisar"]
            campo.initial, campo.disabled = True, True
            campo.help_text = _("Obligatorio por decisión de la administración de la aplicación.")

    def clean(self):
        datos = super().clean()
        datos["revisar"] = self.revision == "obligatoria" or bool(datos.get("revisar"))
        return datos


class QueOcultarTexto(ConRevision, QueOcultar):
    pass


class ConfiguracionDocumento(ConRevision, QueOcultar, Salida):
    """Qué datos ocultar y cómo se genera el PDF. Admite `obligatorio`, para el modo seguro (ver `Salida`), y
    `revision` (ver `ConRevision`)."""

    field_order = (
        "perfil",
        "infotipos",
        "listas",
        "excepciones",
        "modo_seguro",
        "capa_texto",
        "conservar_codigos",
        "anonimizar_firmas",
        "anonimizar_logos",
        "anonimizar_sellos",
        "revisar",
    )


class ConfiguracionLote(ConfiguracionDocumento):
    coherente = forms.BooleanField(
        label=_("El mismo seudónimo para el mismo dato en todos los documentos"),
        required=False,
        initial=True,
        help_text=_(
            "Permite relacionar los documentos entre sí. Si no, cada documento tiene sus propios seudónimos."
        ),
    )

    def __init__(self, *args, pseudonimizar: bool = True, **kw):
        super().__init__(*args, **kw)
        if not pseudonimizar:
            del self.fields["coherente"]
