"""Recepción de documentos: solo se acepta un formato que se pueda tratar, reconocido por su contenido.

Al subirlos solo se hacen las comprobaciones inmediatas (tamaño y formato) y se guardan cifrados, uno a uno: la
respuesta no espera y un lote no queda entero en memoria. El antivirus y el análisis en un proceso aislado se
hacen después, en segundo plano (`comprobar`, desde `tareas.validar`). Ningún documento entra en la cola de
proceso sin haberlos superado.
"""

import re
from dataclasses import dataclass

from django.core.files.uploadedfile import UploadedFile

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from motor.aislado import Limite, ejecutar
from motor.formatos import FORMATOS, decodificar, reconocer
from parametros.valores import leer

from . import antivirus
from .errores import mensaje_rechazo
from .models import Contenido, Documento, Trabajo

ESPERA_INICIAL = 60
MODULOS = {"pdf": "motor.pdf", "docx": "motor.word", "pptx": "motor.powerpoint", "xlsx": "motor.excel"}


class Rechazo(Exception):
    def __init__(self, codigo: str, **datos):
        super().__init__(codigo)
        self.codigo, self.datos = codigo, datos

    @property
    def mensaje(self) -> str:
        return mensaje_rechazo(self.codigo, self.datos)

    @property
    def cifras(self) -> dict:
        """Los datos del mensaje que se pueden guardar con el documento: solo números."""
        return {k: v for k, v in self.datos.items() if isinstance(v, int)}


@dataclass(frozen=True)
class Recibido:
    """Fichero que ha superado las comprobaciones inmediatas. Su contenido se vuelve a leer al guardarlo."""

    fichero: UploadedFile
    nombre: str
    formato: str
    comprobado: bool  # no necesita la comprobación en segundo plano: texto, sin antivirus

    def datos(self) -> bytes:
        self.fichero.seek(0)
        return self.fichero.read()


def es_pdf(cabecera: bytes) -> bool:
    # La norma admite bytes antes de la cabecera; los lectores la buscan en el primer kilobyte.
    return b"%PDF-" in cabecera[:1024]


def auditar(r: Rechazo, *, request=None, usuario: str = "", trabajo=None) -> None:
    """Sin el nombre del fichero, que puede contener datos personales."""
    extra = {"amenaza": re.sub(r"[^\w.:-]", "_", r.datos["amenaza"])[:80]} if r.codigo == "virus" else {}
    registrar(
        Operacion.RECHAZAR_FICHERO,
        Resultado.RECHAZADO,
        request=request,
        usuario=usuario,
        trabajo=trabajo,
        motivo=r.codigo,
        **extra,
    )


def _texto(datos: bytes, documentos) -> None:
    texto = decodificar(datos)[0]
    if len(texto) > documentos.caracteres:
        raise Rechazo("caracteres", n=len(texto), max=documentos.caracteres)
    if not texto.strip():
        raise Rechazo("vacio")


def recibir(fichero, request=None) -> Recibido:
    """Comprobaciones inmediatas del fichero subido. Lanza `Rechazo` con un motivo comprensible si no se acepta."""
    documentos = leer("documentos")
    try:
        if fichero.size > documentos.tamano * 1024**2:
            raise Rechazo("tamano", mb=documentos.tamano)
        fichero.seek(0)
        datos = fichero.read()
        formato = reconocer(datos, fichero.name or "")
        if formato is None:
            raise Rechazo("tipo")
        texto = FORMATOS[formato].clase == "texto"
        if texto:
            _texto(datos, documentos)
    except Rechazo as r:
        auditar(r, request=request)
        raise
    return Recibido(fichero, fichero.name or "", formato, comprobado=texto and not antivirus.activo())


def comprobar(datos: bytes, formato: str) -> int:
    """Antivirus y análisis en un proceso aislado. Devuelve las páginas (0 en los de texto). Lanza `Rechazo`."""
    documentos, proceso = leer("documentos"), leer("proceso")
    if antivirus.activo():
        try:
            amenaza = antivirus.analizar(datos)
        except antivirus.NoDisponible:
            raise Rechazo("antivirus") from None
        if amenaza:
            raise Rechazo("virus", amenaza=amenaza)
    if FORMATOS[formato].clase == "texto":
        _texto(datos, documentos)
        return 0  # el uso de un texto se cuenta en caracteres
    try:
        analisis = ejecutar(
            f"{MODULOS.get(formato, 'motor.imagenes')}:analizar",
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
    return paginas


def guardar(trabajo: Trabajo, recibidos: list[Recibido]) -> list[Documento]:
    """Crea los documentos del trabajo con el nombre y el contenido cifrados, y pide comprobar los que lo
    necesiten. Se identifican por un UUID. Los ficheros se leen de uno en uno."""
    from .tareas import validar_despues

    inicio = trabajo.documentos.count()
    creados = []
    for i, r in enumerate(recibidos, start=inicio + 1):
        estado = Documento.Estado.EN_COLA if r.comprobado else Documento.Estado.VALIDANDO
        d = Documento.objects.create(trabajo=trabajo, orden=i, formato=r.formato, estado=estado)
        d.guardar(Contenido.Tipo.NOMBRE, r.nombre)
        d.guardar(Contenido.Tipo.ORIGINAL, r.datos())
        if not r.comprobado:
            validar_despues(d.pk)
        creados.append(d)
    return creados
