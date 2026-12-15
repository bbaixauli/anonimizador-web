"""Paquetes Office Open XML (Word, Excel, PowerPoint): un ZIP de partes XML relacionadas. Se ejecuta en el proceso
aislado, como todo lo que abre un documento.

Se leen con límites (número de partes, tamaño descomprimido, proporción de compresión) y con un analizador XML
que no resuelve entidades, no carga DTD y no accede a la red: un documento preparado no puede leer ficheros del
servidor ni agotar la memoria. Al escribir, las partes van en el mismo orden y sin fechas.
"""

import io
import posixpath
import zipfile
from dataclasses import dataclass, field

from lxml import etree

MAXIMO_PARTES = 5000
MAXIMO_DESCOMPRIMIDO = 500 * 1024**2
MAXIMO_PROPORCION = 200  # descomprimido / comprimido, por parte
FECHA = (1980, 1, 1, 0, 0, 0)

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "v": "urn:schemas-microsoft-com:vml",
    "o": "urn:schemas-microsoft-com:office:office",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "dgm": "http://schemas.openxmlformats.org/drawingml/2006/diagram",
    "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
}
TIPO_RELACION = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
DOCUMENTO_PRINCIPAL = TIPO_RELACION + "officeDocument"


class NoValido(ValueError):
    """El fichero no es un paquete Office Open XML que se pueda tratar con seguridad."""


def q(nombre: str) -> str:
    """`w:t` → `{espacio}t`."""
    prefijo, local = nombre.split(":")
    return f"{{{NS[prefijo]}}}{local}"


def local(elemento) -> str:
    return etree.QName(elemento).localname if isinstance(elemento.tag, str) else ""


_ANALIZADOR = etree.XMLParser(
    resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False
)


def analizar_xml(datos: bytes):
    try:
        arbol = etree.fromstring(datos, _ANALIZADOR)
    except etree.XMLSyntaxError as e:
        raise NoValido("XML mal formado") from e
    if arbol.getroottree().docinfo.doctype:
        raise NoValido("XML con DTD")  # OOXML no las usa: solo pueden servir para atacar al analizador
    return arbol


@dataclass
class Relacion:
    id: str
    tipo: str
    destino: str  # la parte, ya resuelta, o la dirección si es externa
    externa: bool

    @property
    def clase(self) -> str:
        return self.tipo.rsplit("/", 1)[-1]


@dataclass
class Paquete:
    partes: dict[str, bytes]
    orden: list[str]
    xml: dict[str, object] = field(default_factory=dict)  # partes XML ya analizadas, que se escriben así

    @classmethod
    def abrir(cls, datos: bytes) -> "Paquete":
        if datos[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise NoValido("cifrado o en formato antiguo")  # un OOXML cifrado va dentro de un fichero OLE
        try:
            z = zipfile.ZipFile(io.BytesIO(datos))
            entradas = z.infolist()
            if len(entradas) > MAXIMO_PARTES:
                raise NoValido("demasiadas partes")
            total, partes, orden = 0, {}, []
            for e in entradas:
                nombre = e.filename
                if e.is_dir():
                    continue
                if nombre.startswith("/") or ".." in nombre.split("/") or "\\" in nombre or nombre in partes:
                    raise NoValido("nombre de parte no válido")
                if e.flag_bits & 0x1:
                    raise NoValido("parte cifrada")
                total += e.file_size
                if total > MAXIMO_DESCOMPRIMIDO or e.file_size > MAXIMO_PROPORCION * max(
                    e.compress_size, 1024
                ):
                    raise NoValido("demasiado grande al descomprimir")
                partes[nombre] = z.read(e)
                orden.append(nombre)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, NotImplementedError) as e:
            raise NoValido("ZIP dañado") from e
        if "[Content_Types].xml" not in partes or "_rels/.rels" not in partes:
            raise NoValido("no es un paquete Office Open XML")
        return cls(partes, orden)

    # --- Partes

    def arbol(self, nombre: str):
        if nombre not in self.xml:
            self.xml[nombre] = analizar_xml(self.partes[nombre])
        return self.xml[nombre]

    def es_xml(self, nombre: str) -> bool:
        tipo = self.tipo(nombre)
        return tipo.endswith("xml") or nombre.endswith((".xml", ".rels"))

    def tipos(self):
        return self.arbol("[Content_Types].xml")

    def tipo(self, nombre: str) -> str:
        t = self.tipos()
        for o in t.iter(q("ct:Override")):
            if o.get("PartName", "").lstrip("/") == nombre:
                return o.get("ContentType", "")
        extension = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
        for d in t.iter(q("ct:Default")):
            if d.get("Extension", "").lower() == extension:
                return d.get("ContentType", "")
        return ""

    def borrar(self, nombre: str) -> None:
        """Borra la parte, sus relaciones y su tipo. Las relaciones hacia ella se quitan con `quitar_relacion`."""
        for n in (nombre, _rels(nombre)):
            self.partes.pop(n, None)
            self.xml.pop(n, None)
            if n in self.orden:
                self.orden.remove(n)
        t = self.tipos()
        for o in list(t.iter(q("ct:Override"))):
            if o.get("PartName", "").lstrip("/") == nombre:
                t.remove(o)

    def poner(self, nombre: str, datos: bytes, tipo: str | None = None) -> None:
        if nombre not in self.partes:
            self.orden.append(nombre)
        self.partes[nombre] = datos
        self.xml.pop(nombre, None)
        if tipo:
            extension = nombre.rsplit(".", 1)[-1].lower()
            t = self.tipos()
            if not any(d.get("Extension", "").lower() == extension for d in t.iter(q("ct:Default"))):
                etree.SubElement(t, q("ct:Default"), Extension=extension, ContentType=tipo)

    # --- Relaciones

    def relaciones(self, origen: str) -> list[Relacion]:
        """Las relaciones de una parte («» para las del paquete)."""
        nombre = _rels(origen)
        if nombre not in self.partes:
            return []
        carpeta = posixpath.dirname(origen)
        salida = []
        for r in self.arbol(nombre).iter(q("pr:Relationship")):
            externa = r.get("TargetMode") == "External"
            destino = r.get("Target", "")
            if not externa:
                destino = (
                    destino.lstrip("/")
                    if destino.startswith("/")
                    else posixpath.normpath(posixpath.join(carpeta, destino))
                )
            salida.append(Relacion(r.get("Id", ""), r.get("Type", ""), destino, externa))
        return salida

    def quitar_relacion(self, origen: str, id_: str) -> None:
        nombre = _rels(origen)
        if nombre in self.partes:
            arbol = self.arbol(nombre)
            for r in list(arbol.iter(q("pr:Relationship"))):
                if r.get("Id") == id_:
                    arbol.remove(r)

    def cambiar_destino(self, origen: str, id_: str, destino: str) -> None:
        carpeta = posixpath.dirname(origen)
        for r in self.arbol(_rels(origen)).iter(q("pr:Relationship")):
            if r.get("Id") == id_:
                r.set("Target", posixpath.relpath(destino, carpeta or "."))

    def anadir_relacion(self, origen: str, tipo: str, destino: str) -> str:
        """Añade una relación interna y devuelve su identificador."""
        nombre = _rels(origen)
        arbol = self.arbol(nombre)
        usados = {r.get("Id") for r in arbol.iter(q("pr:Relationship"))}
        n = len(usados) + 1
        while f"rIdAnon{n}" in usados:
            n += 1
        carpeta = posixpath.dirname(origen)
        etree.SubElement(
            arbol,
            q("pr:Relationship"),
            Id=f"rIdAnon{n}",
            Type=tipo,
            Target=posixpath.relpath(destino, carpeta or "."),
        )
        return f"rIdAnon{n}"

    def principal(self) -> str:
        for r in self.relaciones(""):
            if r.tipo == DOCUMENTO_PRINCIPAL and not r.externa:
                return r.destino
        raise NoValido("sin documento principal")

    def sin_referencias(self) -> list[str]:
        """Partes a las que no llega ninguna relación desde el paquete: se borran al guardar."""
        alcanzadas, pendientes = set(), [""]
        while pendientes:
            origen = pendientes.pop()
            for r in self.relaciones(origen):
                if not r.externa and r.destino in self.partes and r.destino not in alcanzadas:
                    alcanzadas.add(r.destino)
                    pendientes.append(r.destino)
        return [
            n
            for n in self.orden
            if n not in alcanzadas and n != "[Content_Types].xml" and not n.endswith(".rels")
        ]

    # --- Guardar

    def guardar(self) -> bytes:
        for n in self.sin_referencias():
            self.borrar(n)
        # Relaciones de partes que ya no existen.
        for n in [n for n in self.orden if n.endswith(".rels")]:
            if n != "_rels/.rels" and _origen(n) not in self.partes:
                self.borrar(n)
        salida = io.BytesIO()
        with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
            for nombre in ["[Content_Types].xml", *[n for n in self.orden if n != "[Content_Types].xml"]]:
                if nombre in self.xml:
                    datos = etree.tostring(
                        self.xml[nombre], xml_declaration=True, encoding="UTF-8", standalone=True
                    )
                else:
                    datos = self.partes[nombre]
                info = zipfile.ZipInfo(nombre, FECHA)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                z.writestr(info, datos)
        return salida.getvalue()


def _rels(parte: str) -> str:
    carpeta, nombre = posixpath.split(parte)
    return posixpath.join(carpeta, "_rels", f"{nombre}.rels")


def _origen(rels: str) -> str:
    carpeta, nombre = posixpath.split(rels)
    return posixpath.join(posixpath.dirname(carpeta), nombre.removesuffix(".rels"))
