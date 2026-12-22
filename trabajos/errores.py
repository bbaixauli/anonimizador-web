"""Motivos por los que falla un documento y qué puede hacer la persona que lo envió."""

from django.utils.translation import gettext_lazy as _

MENSAJES = {
    "interno": _("Se ha producido un error inesperado. Vuelve a intentarlo y, si continúa, avisa a soporte."),
    "interrumpido": _("El proceso se ha interrumpido varias veces. Vuelve a intentarlo más tarde."),
    "modelo_sin_configurar": _("La aplicación no tiene configurado el modelo de detección. Avisa a soporte."),
    "modelo_no_disponible": _("El modelo de detección no responde. Vuelve a intentarlo más tarde."),
    "almacen_no_disponible": _("El almacenamiento de documentos no responde. Vuelve a intentarlo más tarde."),
    "contenido_perdido": _("El contenido del documento ya no está disponible. Vuelve a enviarlo."),
    "modelo_respuesta": _("El modelo de detección no ha dado una respuesta válida. Vuelve a intentarlo."),
    "modelo_rechaza": _("El modelo de detección rechaza la petición. Avisa a soporte."),
    "patron_costoso": _(
        "Una expresión regular de un tipo de dato propio tarda demasiado con este documento. Simplifícala."
    ),
    "patron_no_valido": _("Una expresión regular de un tipo de dato propio no es válida."),
    "ocr_no_disponible": _(
        "El servidor no tiene instalado el reconocimiento de texto en castellano. Avisa a soporte."
    ),
    "ocr_fallo": _("No se ha podido leer alguna página escaneada. Prueba con un escaneo de más calidad."),
    "documento_no_valido": _(
        "El PDF no se puede leer: puede estar dañado o protegido. Prueba a guardarlo de nuevo como PDF desde el "
        "programa con el que se creó."
    ),
    "documento_complejo": _(
        "El documento necesita más memoria o tiempo del permitido. Prueba a dividirlo en partes más pequeñas."
    ),
    "dato_sin_situar": _(
        "Se ha detectado un dato que no se puede situar en el documento, así que no se puede ocultar con "
        "garantías. Prueba con el modo seguro o avisa a soporte."
    ),
    "redaccion_fallo": _("No se ha podido generar el documento resultante. Prueba con el modo seguro."),
    "limpieza_fallo": _(
        "No se han podido limpiar los elementos ocultos del documento. Prueba con el modo seguro, que convierte "
        "las páginas en imágenes."
    ),
    "verificacion_imposible": _(
        "No se ha podido comprobar que el resultado no contiene datos, así que no se entrega. Prueba con el modo "
        "seguro o con un documento más pequeño."
    ),
    "verificacion_fallo": _(
        "El resultado todavía contenía algún dato detectado y no se entrega. Prueba con el modo seguro y, si "
        "continúa, avisa a soporte."
    ),
}

AVISOS = {
    "vision_no_disponible": _(
        "La lectura con el modelo con visión está activada, pero no hay ningún modelo configurado: las páginas "
        "escaneadas se han leído solo con Tesseract."
    ),
    "vision_fallo": _(
        "El modelo con visión ha fallado y alguna página escaneada se ha leído solo con Tesseract. Revisa el "
        "resultado con atención."
    ),
    "vision_sin_situar": _(
        "El modelo con visión ha leído texto que no se ha podido situar en la página. Si contenía datos, se ha "
        "ocultado toda la zona escaneada."
    ),
    "ocr_baja_confianza": _(
        "Alguna página escaneada se ha leído con poca seguridad y puede quedar algún dato sin ocultar. Revisa "
        "el resultado con atención."
    ),
    "modo_seguro": _(
        "Modo seguro: las páginas son imágenes. Se pierde calidad, el texto no se puede seleccionar como en el "
        "original y el documento no se puede leer con un lector de pantalla."
    ),
    "modo_seguro_texto": _(
        "Modo seguro con capa de texto: se puede buscar y seleccionar, pero la estructura del documento se pierde "
        "y no es accesible con un lector de pantalla."
    ),
    "datos_restantes": _(
        "Al verificar el resultado se ha vuelto a encontrar algún dato detectado: revisa la lista antes de "
        "usarlo. En lo leído con OCR puede ser un falso aviso, por un texto parecido."
    ),
    "firmado": _("El documento original estaba firmado electrónicamente. El resultado ya no lleva la firma."),
    "graficos_ocultos": _("Se han ocultado firmas, logos o sellos del documento como zonas en negro."),
    "graficos_sin_vision": _(
        "No se han buscado firmas manuscritas, logos ni sellos en las imágenes: la aplicación no tiene "
        "configurado el modelo con visión. Revísalas tú."
    ),
    "graficos_fallo": _(
        "El modelo con visión ha fallado y no se han revisado todas las imágenes en busca de firmas, logos o "
        "sellos. Revisa el resultado con atención."
    ),
    "graficos_omitidos": _(
        "El documento tiene demasiadas imágenes distintas: solo se han revisado las primeras en busca de firmas, "
        "logos o sellos. Revisa el resultado con atención."
    ),
    "sustituto_pequeno": _(
        "Algún dato ocupaba tan poco espacio que su sustituto se ha escrito con una letra muy pequeña."
    ),
    "cambios": _(
        "El documento tenía control de cambios: se han aceptado, y lo borrado ya no está en el resultado."
    ),
    "campos": _(
        "Los campos del documento, como los vínculos o las referencias, se han convertido en su texto: ya no se "
        "actualizan."
    ),
    "comentarios": _("Se han quitado los comentarios del documento."),
    "oculto": _("Se ha quitado el texto oculto del documento."),
    "objetos": _("Se han quitado los objetos incrustados, como otros documentos u hojas de cálculo."),
    "graficos": _("Se han quitado los gráficos y los diagramas: pueden contener datos que no se ven."),
    "imagenes_quitadas": _(
        "Se han quitado algunas imágenes en un formato que no se puede leer, como EMF, WMF o SVG."
    ),
    "recortes": _(
        "Algunas imágenes estaban recortadas: se han recortado de verdad, y lo que no se veía ya no está en el "
        "fichero."
    ),
    "diapositivas_ocultas": _("Se han quitado las diapositivas ocultas."),
    "hojas_ocultas": _("Se han quitado las hojas ocultas."),
    "filas_ocultas": _("Las filas y columnas ocultas se muestran: su contenido se ha tratado como el resto."),
    "formulas": _(
        "Las fórmulas se han cambiado por su último resultado: ya no se recalculan, para que no permitan "
        "recuperar los datos ocultados."
    ),
    "formulas_sustituidas": _(
        "El resultado de alguna fórmula contenía datos y se ha sustituido. Revisa los cálculos que dependían de "
        "ellos."
    ),
    "nombres": _("Se han quitado los nombres definidos del libro."),
    "tablas_dinamicas": _(
        "Se han quitado las tablas dinámicas y su caché, que guarda una copia de los datos de origen."
    ),
    "vinculos_externos": _(
        "Se han quitado los vínculos a otros libros y los valores que guardaban de ellos."
    ),
    "conexiones": _("Se han quitado las conexiones a datos externos y sus consultas."),
    "entidad_no_localizada": _(
        "El modelo ha señalado algún dato que no se ha encontrado en el texto. Revisa el resultado con atención."
    ),
}


class ErrorProceso(Exception):
    """Fallo previsto. El código se guarda y se audita: no puede contener datos del documento."""

    def __init__(self, codigo: str, *, reintentable: bool = False):
        if codigo not in MENSAJES:
            raise ValueError("código de error desconocido")
        super().__init__(codigo)
        self.codigo, self.reintentable = codigo, reintentable

    @property
    def mensaje(self) -> str:
        return str(MENSAJES[self.codigo])


class Cancelado(Exception):
    """El trabajo se ha cancelado, o lo está procesando otra tarea."""


# Motivos por los que no se admite un fichero subido. Siguen al nombre del fichero: «informe.pdf» ocupa más…
RECHAZOS = {
    "tamano": _("ocupa más de %(mb)s MB."),
    "tipo": _(
        "no tiene un formato admitido. Se admiten PDF, Word (DOCX), PowerPoint (PPTX), Excel (XLSX), TXT, CSV, "
        "Markdown, JPG, PNG y TIFF, comprobados por su contenido; los de texto, en UTF-8, UTF-16 o Windows-1252."
    ),
    "caracteres": _("tiene %(n)s caracteres y el máximo es %(max)s. Divídelo en varios ficheros."),
    "cifrado": _("está protegido con contraseña. Guárdalo sin contraseña y vuelve a subirlo."),
    "danado": _("está dañado o no se puede leer. Prueba a abrirlo y guardarlo de nuevo como PDF."),
    "vacio": _("no tiene páginas o están en blanco."),
    "paginas": _("tiene %(n)s páginas y el máximo es %(max)s. Divídelo en varios documentos."),
    "complejo": _(
        "es demasiado complejo para tratarlo de forma segura. Prueba a guardarlo de nuevo como PDF."
    ),
    "macros": _("contiene macros. Guárdalo sin macros (.docx, .pptx o .xlsx) y vuelve a subirlo."),
    "virus": _("el antivirus ha detectado una amenaza. No se ha guardado."),
    "antivirus": _("no se ha podido analizar con el antivirus. Inténtalo de nuevo más tarde."),
}
RECHAZOS["interno"] = _("no se ha podido comprobar. Vuelve a subirlo y, si continúa, avisa a soporte.")
# Cuando el rechazo llega después de la subida no se conocen siempre las cifras del mensaje.
_SIN_CIFRAS = {
    "tamano": _("ocupa más de lo permitido."),
    "caracteres": _("tiene más caracteres de los permitidos. Divídelo en varios ficheros."),
    "paginas": _("tiene más páginas de las permitidas. Divídelo en varios documentos."),
}


def mensaje_rechazo(codigo: str, datos: dict | None = None) -> str:
    try:
        return str(RECHAZOS[codigo]) % datos if datos else str(_SIN_CIFRAS.get(codigo, RECHAZOS[codigo]))
    except (KeyError, TypeError, ValueError):
        return str(RECHAZOS.get(codigo, RECHAZOS["interno"]))


# Por qué no se ha procesado un trabajo enviado (`Trabajo.motivo`).
MOTIVOS_TRABAJO = {
    "ficheros_rechazados": _(
        "Algún fichero no se admite, así que no se ha procesado ninguno. Consulta el motivo de cada uno y vuelve "
        "a enviar los demás."
    ),
    "limite_superado": _("Se supera un límite de uso, así que no se ha procesado. Consulta «Mi consumo»."),
}
