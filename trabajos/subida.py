"""Recepción de documentos: solo se acepta un formato que se pueda tratar, reconocido por su contenido."""

import re
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from motor.aislado import Limite, ejecutar
from motor.formatos import FORMATOS, decodificar, reconocer
from parametros.valores import leer

from . import antivirus
from .models import Contenido, Documento, Trabajo

MOTIVOS = {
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
ESPERA_INICIAL = 60


class Rechazo(Exception):
    def __init__(self, codigo: str, **datos):
        super().__init__(codigo)
        self.codigo, self.datos = codigo, datos

    @property
    def mensaje(self) -> str:
        return str(MOTIVOS[self.codigo]) % self.datos if self.datos else str(MOTIVOS[self.codigo])


@dataclass(frozen=True)
class Aceptado:
    nombre: str
    datos: bytes
    paginas: int
    formato: str = "pdf"


def es_pdf(cabecera: bytes) -> bool:
    # La norma admite bytes antes de la cabecera; los lectores la buscan en el primer kilobyte.
    return b"%PDF-" in cabecera[:1024]


def validar(fichero, request=None) -> Aceptado:
    """Comprueba el fichero subido. Lanza `Rechazo` con un motivo comprensible si no se acepta."""
    documentos, proceso = leer("documentos"), leer("proceso")
    try:
        if fichero.size > documentos.tamano * 1024**2:
            raise Rechazo("tamano", mb=documentos.tamano)
        datos = fichero.read()
        formato = reconocer(datos, fichero.name or "")
        if formato is None:
            raise Rechazo("tipo")
        if antivirus.activo():
            try:
                amenaza = antivirus.analizar(datos)
            except antivirus.NoDisponible:
                raise Rechazo("antivirus") from None
            if amenaza:
                raise Rechazo("virus", amenaza=amenaza)
        if FORMATOS[formato].clase == "texto":
            texto = decodificar(datos)[0]
            if len(texto) > documentos.caracteres:
                raise Rechazo("caracteres", n=len(texto), max=documentos.caracteres)
            if not texto.strip():
                raise Rechazo("vacio")
            paginas = 0  # el uso de un texto se cuenta en caracteres
        else:
            modulos = {
                "pdf": "motor.pdf",
                "docx": "motor.word",
                "pptx": "motor.powerpoint",
                "xlsx": "motor.excel",
            }
            modulo = modulos.get(formato, "motor.imagenes")
            try:
                analisis = ejecutar(
                    f"{modulo}:analizar",
                    datos,
                    memoria_mb=proceso.memoria,
                    segundos=min(proceso.tiempo, ESPERA_INICIAL),
                )
            except Limite:
                raise Rechazo("complejo") from None
            if problema := analisis.get("problema"):
                raise Rechazo(problema)
            paginas = analisis["paginas"]
            if paginas > documentos.paginas:
                raise Rechazo("paginas", n=paginas, max=documentos.paginas)
    except Rechazo as r:
        # Sin el nombre del fichero, que puede contener datos personales.
        extra = {"amenaza": re.sub(r"[^\w.:-]", "_", r.datos["amenaza"])[:80]} if r.codigo == "virus" else {}
        registrar(Operacion.RECHAZAR_FICHERO, Resultado.RECHAZADO, request=request, motivo=r.codigo, **extra)
        raise
    return Aceptado(fichero.name or "", datos, paginas, formato)


def guardar(trabajo: Trabajo, aceptados: list[Aceptado]) -> list[Documento]:
    """Crea los documentos del trabajo con el nombre y el contenido cifrados. Se identifican por un UUID."""
    inicio = trabajo.documentos.count()
    creados = []
    for i, a in enumerate(aceptados, start=inicio + 1):
        d = Documento.objects.create(trabajo=trabajo, orden=i, paginas=a.paginas, formato=a.formato)
        d.guardar(Contenido.Tipo.NOMBRE, a.nombre)
        d.guardar(Contenido.Tipo.ORIGINAL, a.datos)
        creados.append(d)
    return creados
