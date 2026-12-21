"""Parámetros que se pueden cambiar desde la aplicación. Los secretos no están aquí: se leen del entorno."""

import json

from django import forms
from django.conf import settings
from django.core.validators import RegexValidator
from django.utils.translation import gettext_lazy as _

from catalogo.predefinidos import GRUPOS
from nucleo.contraste import HEX, parejas


def _entero(etiqueta, defecto, minimo, maximo, ayuda=""):
    rango = _("Entre %(minimo)s y %(maximo)s.") % {"minimo": minimo, "maximo": maximo}
    return forms.IntegerField(
        label=etiqueta,
        initial=defecto,
        min_value=minimo,
        max_value=maximo,
        help_text=f"{ayuda} {rango}".strip(),
    )


def _opciones(etiqueta, defecto, opciones, ayuda=""):
    return forms.ChoiceField(
        label=etiqueta, initial=defecto, choices=opciones, widget=forms.RadioSelect, help_text=ayuda
    )


class Seccion(forms.Form):
    titulo = ""
    descripcion = ""


# Lo que la aplicación pone en cada petición: los parámetros adicionales no lo pueden cambiar.
RESERVADOS = {"model", "messages", "response_format", "stream", "n", "tools", "tool_choice", "functions",
              "function_call"}  # fmt: skip
EJEMPLOS_ADICIONALES = _(
    "Se añaden a cada petición, en JSON. Sirven para quitar el razonamiento, que hace lento el proceso y no "
    'mejora la detección. Según el modelo: {"reasoning_effort": "minimal"} o "none" (OpenAI), '
    '{"reasoning_effort": "disable"} (Gemini), {"chat_template_kwargs": {"enable_thinking": '
    'false}} (Qwen3 en vLLM) o {"think": false} (Ollama). «Comprobar la conexión» indica cuál funciona. '
    "Vacío o {} si no hace falta."
)


def _adicionales(etiqueta, ayuda=EJEMPLOS_ADICIONALES):
    return forms.JSONField(
        label=etiqueta,
        required=False,
        initial={},
        widget=forms.Textarea(attrs={"rows": 2, "class": "json", "spellcheck": "false"}),
        help_text=ayuda,
    )


def limpiar_adicionales(valor) -> dict:
    if valor in (None, ""):
        return {}
    if not isinstance(valor, dict):
        raise forms.ValidationError(_('Debe ser un objeto JSON, entre llaves: {"nombre": valor}.'))
    if prohibidos := sorted(RESERVADOS & set(valor)):
        raise forms.ValidationError(
            _("No se puede cambiar %(campos)s: lo pone la aplicación.") % {"campos": ", ".join(prohibidos)}
        )
    if len(json.dumps(valor)) > 2000:
        raise forms.ValidationError(_("Es demasiado largo: 2000 caracteres como mucho."))
    return valor


class Modelo(Seccion):
    titulo = _("Modelo de lenguaje")
    descripcion = _("El servidor LiteLLM y su clave se configuran en el entorno.")

    deteccion = forms.CharField(
        label=_("Modelo de detección"),
        required=False,
        max_length=200,
        help_text=_("Nombre del modelo en LiteLLM. Sin él, no se pueden procesar textos ni documentos."),
    )
    adicionales = _adicionales(_("Parámetros adicionales del modelo de detección"))
    vision = forms.CharField(
        label=_("Modelo con visión"),
        required=False,
        max_length=200,
        help_text=_("Opcional. Mejora la lectura de los documentos escaneados."),
    )
    adicionales_vision = _adicionales(
        _("Parámetros adicionales del modelo con visión"),
        _("Como los del modelo de detección, para el modelo con visión, que puede estar en otro servidor."),
    )
    espera = _entero(_("Tiempo máximo de cada petición, en segundos"), 120, 5, 900)
    intentos = _entero(
        _("Intentos por petición"), 3, 1, 10, _("Se repite si el servidor falla o responde mal.")
    )
    concurrencia = _entero(_("Peticiones simultáneas por documento"), 4, 1, 32)
    simultaneas = _entero(
        _("Peticiones simultáneas en toda la instalación"),
        0,
        0,
        1000,
        _(
            "Suma las de todos los documentos en proceso, de la detección y de la visión. Ponlo según lo que admita "
            "LiteLLM para poder aumentar las tareas en paralelo sin que rechace peticiones. 0: sin límite."
        ),
    )
    fragmento = _entero(
        _("Caracteres por fragmento"), 3000, 500, 50000, _("El texto largo se analiza por partes.")
    )

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        from django.conf import settings

        from .modelos_litellm import disponibles, opciones

        lista = disponibles()
        if lista is None:
            if settings.LITELLM_BASE_URL:
                aviso = _("No se ha podido obtener la lista de modelos de LiteLLM: escribe el nombre.")
                for campo in ("deteccion", "vision"):
                    self.fields[campo].help_text = f"{self.fields[campo].help_text} {aviso}"
            return
        for campo in ("deteccion", "vision"):
            actual = self.data.get(campo) if self.is_bound else self.initial.get(campo)
            self.fields[campo].widget = forms.Select(
                choices=opciones(lista, actual or "", vision=campo == "vision")
            )
            self.fields[campo].help_text = _("Los que ofrece LiteLLM. %(ayuda)s") % {
                "ayuda": self.fields[campo].help_text
            }
        # Si solo hay uno, se propone: hay que guardar igualmente.
        if not self.is_bound and not self.initial.get("deteccion") and len(lista) == 1:
            self.initial["deteccion"] = lista[0]["nombre"]

    def clean_adicionales(self):
        return limpiar_adicionales(self.cleaned_data.get("adicionales"))

    def clean_adicionales_vision(self):
        return limpiar_adicionales(self.cleaned_data.get("adicionales_vision"))


class Lectura(Seccion):
    titulo = _("Lectura de escaneados")

    vision = _opciones(
        _("Uso del modelo con visión"),
        "desactivado",
        [
            ("desactivado", _("Desactivado")),
            ("dudosas", _("Solo en las páginas que se leen con poca confianza")),
            ("siempre", _("En todas las páginas escaneadas")),
        ],
        _(
            "Tesseract se equivoca a veces sin indicarlo: «todas» es la opción que menos datos deja sin detectar."
        ),
    )
    idiomas = forms.MultipleChoiceField(
        label=_("Idiomas"),
        initial=["spa"],
        widget=forms.CheckboxSelectMultiple,
        choices=[
            ("spa", _("Castellano")),
            ("cat", _("Catalán y valenciano")),
            ("glg", _("Gallego")),
            ("eus", _("Euskera")),
            ("eng", _("Inglés")),
        ],
        help_text=_("Cada idioma añadido hace más lenta la lectura."),
    )
    resolucion = _entero(_("Resolución de lectura, en puntos por pulgada"), 300, 150, 600)
    confianza = _entero(
        _("Confianza mínima, en porcentaje"),
        70,
        0,
        100,
        _("Se avisa de las páginas que se leen con menos confianza."),
    )


class Documentos(Seccion):
    titulo = _("Documentos")

    caracteres = _entero(_("Caracteres por texto"), 100_000, 1000, 2_000_000)
    tamano = _entero(_("Tamaño máximo de cada fichero, en MB"), 50, 1, 500)
    paginas = _entero(_("Páginas por documento"), 300, 1, 5000)
    ficheros = _entero(_("Documentos por lote"), 100, 2, 500)


class Proceso(Seccion):
    titulo = _("Proceso")

    umbral = _entero(
        _("Confianza mínima de las reglas, en porcentaje"),
        50,
        0,
        100,
        _(
            "Un valor más bajo oculta más datos, también alguno que no lo es. No afecta a lo que encuentra el modelo."
        ),
    )
    memoria = _entero(
        _("Memoria máxima para leer cada documento, en MB"),
        1024,
        256,
        8192,
        _("Un documento que necesite más se rechaza. Protege el servidor de ficheros mal formados."),
    )
    tiempo = _entero(
        _("Tiempo máximo para leer cada documento, en segundos"),
        300,
        30,
        3600,
        _("Al subirlo, la comprobación inicial tiene como mucho 60 segundos."),
    )
    lote = _entero(
        _("Documentos de lote de cada persona en la cola a la vez"),
        2,
        1,
        32,
        _(
            "El resto espera su turno: así un lote grande no retrasa los trabajos de los demás. Súbelo si suele "
            "haber tareas libres; conviene que no pase de las tareas simultáneas del worker."
        ),
    )
    modo_seguro = _opciones(
        _("Modo seguro"),
        "opcional",
        [("opcional", _("Lo elige cada persona")), ("obligatorio", _("Obligatorio"))],
        _(
            "Convierte las páginas en imágenes para reducir al mínimo los restos ocultos. El resultado no se "
            "puede seleccionar ni leer con un lector de pantalla."
        ),
    )
    verificacion = _opciones(
        _("Si al verificar el resultado quedan datos detectados"),
        "avisar",
        [
            ("avisar", _("Se entrega con un aviso que indica qué datos quedan y dónde")),
            ("bloquear", _("No se entrega")),
        ],
        _(
            "Antes de entregarlo, se vuelve a leer el resultado, también con OCR, y se buscan los datos "
            "detectados. En lo leído con OCR se admiten erratas, así que puede avisar de algo que no es un "
            "dato: con el aviso, quien lo recibe decide si le basta."
        ),
    )
    revision = _opciones(
        _("Revisión de las detecciones"),
        "opcional",
        [
            ("desactivada", _("No se ofrece")),
            ("opcional", _("La elige cada persona")),
            ("obligatoria", _("Obligatoria")),
        ],
        _(
            "Antes de generar el resultado de un texto o un documento, la persona ve lo detectado y decide qué "
            "se oculta. No se aplica a los lotes ni a la API."
        ),
    )


class Retencion(Seccion):
    titulo = _("Retención")
    descripcion = _("Los originales se borran siempre al terminar el proceso o al caducar su revisión.")

    resultados = _entero(_("Horas que se conservan los resultados"), 24, 1, 720)
    borradores = _entero(_("Horas que se conserva un trabajo sin terminar de preparar"), 24, 1, 168)
    revision = _entero(
        _("Horas que se conserva un trabajo pendiente de revisión"),
        24,
        1,
        168,
        _("Pasado el plazo, se borra con su original sin generar el resultado."),
    )
    correspondencias = _entero(_("Días que se conservan las tablas de correspondencias"), 30, 1, 3650)
    auditoria = _entero(_("Días que se conserva la auditoría"), 730, 30, 3650)


class Infotipos(Seccion):
    titulo = _("Tipos de dato predefinidos")
    descripcion = _("Los propios de la organización se crean en «Tipos de dato globales».")

    desactivados = forms.MultipleChoiceField(
        label=_("Tipos de dato que no se ofrecen"),
        required=False,
        initial=[],
        widget=forms.CheckboxSelectMultiple,
        choices=[(grupo, list(infotipos.items())) for grupo, infotipos in GRUPOS],
        help_text=_("No se pueden borrar, pero sí dejar de ofrecer. Los trabajos ya enviados no cambian."),
    )


class Seguridad(Seccion):
    titulo = _("Seguridad")

    intentos_usuario = _entero(
        _("Intentos de acceso por cuenta"),
        5,
        3,
        50,
        _("Debe ser menor que el límite del directorio, para que las cuentas no se bloqueen desde aquí."),
    )
    intentos_direccion = _entero(
        _("Intentos de acceso por dirección IP"), 50, 5, 5000, _("Varias personas pueden compartirla.")
    )
    espera_intentos = _entero(_("Minutos de espera tras superar un límite"), 15, 1, 1440)
    inactividad = _entero(_("Minutos sin actividad para cerrar la sesión"), 30, 5, 480)
    duracion = _entero(
        _("Horas de duración máxima de la sesión"),
        8,
        1,
        24,
        _("Una baja en el directorio no cierra la sesión abierta: este es el tiempo que puede durar."),
    )
    segundo_factor = _opciones(
        _("Segundo factor"),
        "ninguno",
        [
            ("ninguno", _("No se exige")),
            ("todos", _("Para todas las cuentas")),
            ("gestion", _("Solo para administración y auditoría")),
        ],
        _(
            "Lo pide el proveedor de identidad (OpenID Connect): necesita OIDC_ACR_SEGUNDO_FACTOR. A quien se le "
            "exige no puede entrar con el formulario del directorio. La cuenta de emergencia no lo usa."
        ),
    )

    def clean(self):
        datos = super().clean()
        if datos.get("intentos_usuario", 0) > datos.get("intentos_direccion", 1e9):
            self.add_error("intentos_direccion", _("No puede ser menor que el límite por cuenta."))
        if datos.get("segundo_factor", "ninguno") != "ninguno" and not settings.OIDC_ACR_SEGUNDO_FACTOR:
            self.add_error(
                "segundo_factor",
                _(
                    "Hace falta el acceso con OpenID Connect y OIDC_ACR_SEGUNDO_FACTOR: sin ellos no se puede "
                    "comprobar el segundo factor."
                ),
            )
        return datos


class Avisos(Seccion):
    titulo = _("Avisos por correo")
    descripcion = _("El servidor de correo se configura en el entorno.")

    activos = forms.BooleanField(
        label=_("Avisar por correo al terminar un trabajo"),
        required=False,
        initial=False,
        help_text=_("El mensaje nunca incluye nombres de fichero ni datos personales."),
    )
    remitente = forms.EmailField(label=_("Dirección del remitente"), required=False, initial="")

    def clean(self):
        datos = super().clean()
        if datos.get("activos") and not datos.get("remitente") and "remitente" not in self.errors:
            self.add_error("remitente", _("Hace falta para enviar avisos."))
        return datos


def _limite(etiqueta):
    return _entero(etiqueta, 0, 0, 100_000_000, _("0: sin límite."))


class Limites(Seccion):
    titulo = _("Límites de uso")
    descripcion = _(
        "El uso se cuenta siempre. Los límites se comprueban al enviar cada trabajo; los de tokens, con lo ya "
        "consumido, porque no se conocen de antemano. Un documento que falla no cuenta."
    )

    activos = forms.BooleanField(label=_("Aplicar límites de uso"), required=False, initial=False)
    modo = _opciones(
        _("Al superar un límite"),
        "aviso",
        [("aviso", _("Avisar, pero procesar")), ("bloqueo", _("No procesar el trabajo"))],
    )
    usuario_documentos_dia = _limite(_("Documentos al día por persona"))
    usuario_documentos_mes = _limite(_("Documentos al mes por persona"))
    usuario_paginas_dia = _limite(_("Páginas al día por persona"))
    usuario_paginas_mes = _limite(_("Páginas al mes por persona"))
    usuario_tokens_mes = _limite(_("Tokens del modelo al mes por persona"))
    sistema_documentos_dia = _limite(_("Documentos al día en total"))
    sistema_documentos_mes = _limite(_("Documentos al mes en total"))
    sistema_paginas_mes = _limite(_("Páginas al mes en total"))
    sistema_tokens_mes = _limite(_("Tokens del modelo al mes en total"))


class Api(Seccion):
    titulo = _("API")
    descripcion = _(
        "Permite que otras aplicaciones procesen lotes con un token. Cada persona crea los suyos y fija su "
        "configuración al crearlos."
    )

    activa = forms.BooleanField(label=_("Activar la API"), required=False, initial=False)
    caducidad = _entero(_("Días de validez máxima de un token"), 365, 1, 3650)
    renovacion = _entero(
        _(
            "Días sin entrar tras los que dejan de funcionar los tokens de una cuenta del proveedor de identidad"
        ),
        30,
        1,
        365,
        _(
            "Con OpenID Connect no se puede comprobar en el directorio si la persona sigue teniendo acceso: sus "
            "tokens funcionan mientras entre en la aplicación al menos con esta frecuencia."
        ),
    )


def _color(etiqueta, defecto, ayuda=""):
    return forms.CharField(
        label=etiqueta,
        initial=defecto,
        max_length=7,
        validators=[RegexValidator(HEX.pattern, _("Escribe el color como #RRGGBB, por ejemplo #0b4f8a."))],
        help_text=ayuda,
        widget=forms.TextInput(attrs={"class": "color", "spellcheck": "false", "autocomplete": "off"}),
    )


def _pila(etiqueta, defecto, ayuda):
    return forms.CharField(
        label=etiqueta,
        initial=defecto,
        max_length=200,
        validators=[
            RegexValidator(
                r'^[A-Za-z0-9 ,"\'-]+$',
                _("Solo nombres de tipos de letra separados por comas, con comillas si tienen espacios."),
            )
        ],
        help_text=ayuda,
    )


class Apariencia(Seccion):
    titulo = _("Apariencia")
    descripcion = _(
        "Nombre, colores, tipos de letra y pie de la aplicación. Al guardar se comprueba que los colores "
        "tienen el contraste que exige WCAG 2.1 AA: si alguno no llega, no se guarda nada."
    )

    nombre = forms.CharField(label=_("Nombre de la aplicación"), initial="Anonimizador", max_length=60)
    organizacion = forms.CharField(
        label=_("Organización"),
        initial="",
        required=False,
        max_length=100,
        help_text=_("Aparece en el título de las páginas y en el pie."),
    )
    logo_texto = forms.CharField(
        label=_("Texto alternativo del logotipo"),
        initial="",
        required=False,
        max_length=120,
        help_text=_(
            "Lo que dice el logotipo, normalmente el nombre de la organización. El logotipo se sube más abajo."
        ),
    )
    cabecera = _color(_("Color de la cabecera"), "#083a66")
    marca = _color(_("Color de marca"), "#0b4f8a", _("Botón primario y elementos activos."))
    marca_oscuro = _color(_("Color de marca oscuro"), "#083a66", _("Botón primario al pasar el ratón."))
    sobre_marca = _color(_("Texto sobre la marca y la cabecera"), "#ffffff")
    enlace = _color(_("Enlaces"), "#0b4f8a")
    marca_suave = _color(_("Color de marca suave"), "#eef5fb", _("Fondo del menú activo."))
    texto = _color(_("Texto"), "#1b2430")
    texto_secundario = _color(_("Texto secundario"), "#4d5866", _("Ayudas y notas."))
    borde_control = _color(_("Borde de los controles"), "#6b7685")
    linea = _color(_("Líneas separadoras"), "#c5ccd6", _("Solo decorativas: no se exige contraste."))
    fondo = _color(_("Fondo"), "#ffffff")
    fondo_alt = _color(_("Fondo alternativo"), "#f3f5f8", _("Pie y cabeceras de tabla."))
    foco = _color(_("Foco"), "#005fcc", _("Anillo que marca el elemento activo con el teclado."))
    error = _color(_("Error"), "#a61b1b", _("Errores y botones de peligro."))
    exito = _color(_("Éxito"), "#17603a")
    aviso = _color(_("Advertencia"), "#7a4b00")
    info = _color(_("Información"), "#0b4f8a")
    modo_oscuro = _opciones(
        _("Modo oscuro"),
        "no",
        [("no", _("No: siempre los colores claros")), ("sistema", _("Según la preferencia del equipo"))],
        _(
            "Con la preferencia del equipo, quien tenga el sistema o el navegador en modo oscuro ve los colores "
            "de abajo. También deben cumplir los contrastes."
        ),
    )
    oscuro_cabecera = _color(_("Modo oscuro: cabecera"), "#0b2540")
    oscuro_sobre_cabecera = _color(
        _("Modo oscuro: texto sobre la cabecera"),
        "#ffffff",
        _("Aparte del texto sobre la marca, que suele ser oscuro: el logotipo es la versión en negativo."),
    )
    oscuro_marca = _color(_("Modo oscuro: marca"), "#7cb8f0")
    oscuro_marca_oscuro = _color(_("Modo oscuro: marca al pasar el ratón"), "#a9d0f5")
    oscuro_sobre_marca = _color(_("Modo oscuro: texto sobre la marca"), "#0b1623")
    oscuro_enlace = _color(_("Modo oscuro: enlaces"), "#8cc4f5")
    oscuro_marca_suave = _color(_("Modo oscuro: marca suave"), "#1d3550")
    oscuro_texto = _color(_("Modo oscuro: texto"), "#e6ebf1")
    oscuro_texto_secundario = _color(_("Modo oscuro: texto secundario"), "#a9b4c2")
    oscuro_borde_control = _color(_("Modo oscuro: borde de los controles"), "#7f8b99")
    oscuro_linea = _color(_("Modo oscuro: líneas separadoras"), "#2f3a47")
    oscuro_fondo = _color(_("Modo oscuro: fondo"), "#121820")
    oscuro_fondo_alt = _color(_("Modo oscuro: fondo alternativo"), "#1b2430")
    oscuro_foco = _color(_("Modo oscuro: foco"), "#7fb6ff")
    oscuro_error = _color(_("Modo oscuro: error"), "#ff8a80")
    oscuro_exito = _color(_("Modo oscuro: éxito"), "#6fd49a")
    oscuro_aviso = _color(_("Modo oscuro: advertencia"), "#f0b85a")
    oscuro_info = _color(_("Modo oscuro: información"), "#7cc4f0")
    fuente = _pila(
        _("Tipo de letra"),
        'system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif',
        _(
            "Lista de tipos de letra instalados en los equipos, del preferido al de respaldo. No se descargan."
        ),
    )
    fuente_mono = _pila(
        _("Tipo de letra monoespaciado"),
        'ui-monospace, Consolas, "Courier New", monospace',
        _("Para los códigos y los tokens."),
    )
    unidad = forms.CharField(
        label=_("Unidad responsable"),
        initial="",
        required=False,
        max_length=120,
        help_text=_("Aparece en el pie."),
    )
    soporte = forms.CharField(
        label=_("Canal de soporte"),
        initial="",
        required=False,
        max_length=120,
        help_text=_(
            "Aparece en el pie y en la página de ayuda, por ejemplo una dirección de correo o una extensión."
        ),
    )
    soporte_enlace = forms.CharField(
        label=_("Enlace del canal de soporte"),
        initial="",
        required=False,
        max_length=300,
        validators=[RegexValidator(r"^(https://|mailto:)\S+$", _("Debe empezar por https:// o mailto:."))],
        help_text=_("Opcional. Por ejemplo, mailto:soporte@ejemplo.es."),
    )
    aviso_acceso = forms.CharField(
        label=_("Aviso en la página de acceso"),
        initial="",
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Por ejemplo, que el uso es exclusivo para fines de la organización y queda registrado."),
    )

    COLORES = ("cabecera", "marca", "marca_oscuro", "sobre_marca", "enlace", "marca_suave", "texto",
               "texto_secundario", "borde_control", "linea", "fondo", "fondo_alt", "foco", "error", "exito",
               "aviso", "info")  # fmt: skip
    # Los del modo oscuro tienen además su propio texto sobre la cabecera.
    COLORES_OSCUROS = tuple(f"oscuro_{c}" for c in (*COLORES, "sobre_cabecera"))

    @classmethod
    def oscuros(cls, valores: dict) -> dict:
        """Los colores del modo oscuro, con los nombres de los del claro."""
        return {c.removeprefix("oscuro_"): valores.get(c) for c in cls.COLORES_OSCUROS}

    def clean(self):
        datos = super().clean()
        for campo in (*self.COLORES, *self.COLORES_OSCUROS):
            if datos.get(campo):
                datos[campo] = datos[campo].lower()
        mensaje = _("%(pareja)s: el contraste es %(contraste).2f:1 y debe ser al menos %(minimo).1f:1.")
        if all(datos.get(c) for c in self.COLORES):
            for p in parejas(datos):
                if not p["cumple"]:
                    self.add_error(None, mensaje % p)
        # Se comprueban aunque no esté activado, para que al activarlo ya cumplan.
        if all(datos.get(c) for c in self.COLORES_OSCUROS):
            for p in parejas(self.oscuros(datos), oscuro=True):
                if not p["cumple"]:
                    self.add_error(None, _("Modo oscuro: %(error)s") % {"error": mensaje % p})
        return datos


SECCIONES: dict[str, type[Seccion]] = {
    "modelo": Modelo,
    "lectura": Lectura,
    "documentos": Documentos,
    "proceso": Proceso,
    "infotipos": Infotipos,
    "retencion": Retencion,
    "seguridad": Seguridad,
    "avisos": Avisos,
    "limites": Limites,
    "api": Api,
    "apariencia": Apariencia,
}
