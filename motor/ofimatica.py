"""Tratamiento común de los documentos de Office (Word, PowerPoint): preparar, leer, escribir y verificar. Se
ejecuta en el proceso aislado.

Cada formato es un `Dialecto`: qué relaciones conserva, qué partes tienen texto, cómo son sus párrafos y qué
limpieza propia necesita. El resto es igual para todos:

- `preparar` quita del paquete las propiedades, la miniatura y las firmas. De cada parte conserva solo las
  relaciones de una lista cerrada, y quita lo que usa las demás. Recorta de verdad las imágenes recortadas:
  la parte que no se ve podría contener datos. Pasa a PNG las imágenes que no se pueden leer con OCR en su
  formato, y quita las que no se pueden pasar (vectoriales).
- `leer` devuelve el texto de las partes con contenido, párrafo a párrafo, con los atributos que alguien ha
  escrito (texto alternativo, títulos), y las imágenes, que se leen aparte con OCR.
- `escribir` sustituye cada tramo, aunque esté repartido entre varios fragmentos con distinto formato: el
  sustituto va en el primero y los demás pierden su parte. El formato no cambia.
- `textos` devuelve, para verificar, todo el texto de todas las partes XML, con todos sus atributos, y los
  restos de lo que `preparar` quita.

`leer` y `escribir` recorren el documento preparado de la misma forma: las posiciones coinciden.
"""

import base64
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from lxml import etree
from PIL import Image

from .ooxml import NS, NoValido, Paquete, local, q

R = NS["r"]
FORMATOS_IMAGEN = {"png": "image/png", "jpeg": "image/jpeg", "tiff": "image/tiff"}
GRAFICOS = {"chart", "chartUserShapes", "diagramData", "diagramLayout", "diagramQuickStyle", "diagramColors"}
COMENTARIOS = {
    "comments",
    "commentsExtended",
    "commentsIds",
    "commentsExtensible",
    "people",
    "commentAuthors",
    "authors",
}
OBJETOS = {
    "oleObject",
    "package",
    "control",
    "aFChunk",
    "subDocument",
    "vbaProject",
    "audio",
    "video",
    "media",
}


@dataclass
class Dialecto:
    nombre: str
    tipos_principal: tuple[str, ...]
    conservadas: set[str]
    contenido: Callable[[Paquete], list[str]]  # partes con texto, en orden de lectura
    parrafo: str  # w:p o a:p
    textos: tuple[str, ...]  # elementos con texto que se puede cambiar
    separadores: dict[str, str]  # elemento → carácter que representa
    atributos: list[tuple[str, str]]  # (elemento, atributo) con texto escrito por alguien
    contenedores: tuple[str, ...]  # lo que se quita entero si usa una relación que ya no existe
    prohibidos: list[str] = field(default_factory=list)  # elementos que no puede tener el resultado
    # Textos fuera de párrafos, como las etiquetas guardadas de un gráfico: (elemento, antecesor que debe tener).
    sueltos: list[tuple[str, str]] = field(default_factory=list)
    limpiar: Callable | None = None  # (paquete, avisos) → None: limpieza propia del formato
    # (paquete) → (texto, trozos): lectura propia, para lo que no está en párrafos, como las celdas.
    leer_propio: Callable | None = None
    # (paquete, cambiados) → avisos: tras sustituir, lo que exige el formato. `cambiados`: los elementos (o
    # celdas) cuyo texto ha cambiado.
    retocar: Callable | None = None

    def __post_init__(self):
        self._parrafo = q(self.parrafo)
        self._textos = {q(t) for t in self.textos}
        self._separadores = {q(k): v for k, v in self.separadores.items()}


# --- Utilidades de XML


def quitar(e) -> None:
    padre = e.getparent()
    if padre is None:
        return
    # El texto que sigue al elemento (en OOXML solo espacios) pasa al anterior para no perderlo.
    if e.tail and e.tail.strip():
        anterior = e.getprevious()
        if anterior is not None:
            anterior.tail = (anterior.tail or "") + e.tail
        else:
            padre.text = (padre.text or "") + e.tail
    padre.remove(e)


def desenvolver(e) -> None:
    """Sustituye el elemento por sus hijos."""
    padre = e.getparent()
    if padre is None:
        return
    i = padre.index(e)
    for hijo in list(e):
        padre.insert(i, hijo)
        i += 1
    quitar(e)


def atributo(nombre: str) -> str:
    return q(nombre) if ":" in nombre else nombre


# --- Imágenes


def formato_imagen(datos: bytes) -> str | None:
    if datos.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if datos.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if datos[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    return None


def _convertible(datos: bytes) -> bool:
    """GIF, BMP o WebP: se pasan a PNG. Las vectoriales (EMF, WMF, SVG) no se pueden leer con OCR."""
    return (
        datos[:6] in (b"GIF87a", b"GIF89a")
        or datos[:2] == b"BM"
        or (datos[:4] == b"RIFF" and datos[8:12] == b"WEBP")
    )


def _guardar_imagen(img: Image.Image, formato: str) -> bytes:
    salida = io.BytesIO()
    if formato == "jpeg":
        img.convert("RGB").save(salida, "JPEG", quality=90)
    elif formato == "tiff":
        img.save(salida, "TIFF", compression="tiff_deflate")
    else:
        img.save(salida, "PNG")
    return salida.getvalue()


def _a_png(datos: bytes) -> bytes:
    img = Image.open(io.BytesIO(datos))
    img.load()
    con_alfa = "transparency" in img.info or img.mode in ("RGBA", "LA", "P")
    return _guardar_imagen(img.convert("RGBA" if con_alfa else "RGB"), "png")


def _imagen_utilizable(paquete: Paquete, origen: str, r, convertidas: dict[str, str]) -> bool:
    """La imagen se puede leer con OCR, quizá tras pasarla a PNG."""
    if r.destino in convertidas:
        paquete.cambiar_destino(origen, r.id, convertidas[r.destino])
        return True
    datos = paquete.partes[r.destino]
    if formato_imagen(datos):
        return True
    if not _convertible(datos):
        return False
    try:
        png = _a_png(datos)
    except (OSError, ValueError, Image.DecompressionBombError):
        return False
    nuevo = r.destino.rsplit(".", 1)[0] + "-convertida.png"
    paquete.poner(nuevo, png, FORMATOS_IMAGEN["png"])
    convertidas[r.destino] = nuevo
    paquete.cambiar_destino(origen, r.id, nuevo)
    return True


def _recortar(paquete: Paquete, origen: str, arbol, avisos: set) -> None:
    """Cada imagen recortada se recorta de verdad: lo que no se ve no queda en el fichero."""
    relaciones = {r.id: r for r in paquete.relaciones(origen)}
    for blip in list(arbol.iter(q("a:blip"))):
        recorte = blip.getparent().find(q("a:srcRect"))
        r = relaciones.get(blip.get(q("r:embed"), ""))
        if recorte is None or r is None or r.externa or r.destino not in paquete.partes:
            continue
        lados = [max(0, int(recorte.get(k, "0") or 0)) for k in ("l", "t", "r", "b")]
        if not any(lados):
            continue
        datos = paquete.partes[r.destino]
        formato = formato_imagen(datos)
        if not formato:
            continue
        img = Image.open(io.BytesIO(datos))
        img.load()
        ancho, alto = img.size
        l, t, d, b = lados
        caja = (
            round(ancho * l / 100_000),
            round(alto * t / 100_000),
            round(ancho * (1 - d / 100_000)),
            round(alto * (1 - b / 100_000)),
        )
        if caja[2] - caja[0] < 1 or caja[3] - caja[1] < 1:
            continue
        n = sum(1 for p in paquete.partes if p.startswith(r.destino.rsplit(".", 1)[0] + "-recorte"))
        nuevo = f"{r.destino.rsplit('.', 1)[0]}-recorte{n + 1}.{r.destino.rsplit('.', 1)[1]}"
        paquete.poner(nuevo, _guardar_imagen(img.crop(caja), formato))
        blip.set(q("r:embed"), paquete.anadir_relacion(origen, r.tipo, nuevo))
        for k in ("l", "t", "r", "b"):
            recorte.attrib.pop(k, None)
        avisos.add("recortes")


def _quitar_referencia(e, quitadas: set[str], dialecto: Dialecto) -> None:
    """Quita lo que usa una relación que ya no existe."""
    nombre = local(e)
    if nombre == "svgBlip":  # la versión vectorial de una imagen: queda la normal
        quitar(e.getparent())
        return
    if nombre in ("hlinkClick", "hlinkHover"):  # un vínculo de una forma: la forma se queda
        quitar(e)
        return
    if nombre == "blip" and e.get(q("r:embed")) and e.get(q("r:embed")) not in quitadas:
        e.attrib.pop(q("r:link"), None)  # solo era un vínculo a la imagen original
        return
    contenedores = {q(c) for c in dialecto.contenedores}
    for antecesor in e.iterancestors():
        if antecesor.tag in contenedores:
            quitar(antecesor)
            return
    if nombre == "hyperlink":
        desenvolver(e)
    else:
        quitar(e)


# --- Preparar


def preparar(datos: bytes, dialecto: Dialecto) -> tuple[dict, bytes]:
    paquete = Paquete.abrir(datos)
    principal = paquete.principal()
    tipo = paquete.tipo(principal)
    if tipo not in dialecto.tipos_principal:
        raise NoValido("con macros" if "macroEnabled" in tipo else f"no es un documento de {dialecto.nombre}")
    avisos: set[str] = set()
    firmado = False

    # Del paquete se quitan las propiedades, la miniatura y las firmas.
    for r in paquete.relaciones(""):
        if r.destino != principal:
            firmado = firmado or "signature" in r.tipo
            paquete.quitar_relacion("", r.id)
            if not r.externa:
                paquete.borrar(r.destino)
    if dialecto.limpiar:
        dialecto.limpiar(paquete, avisos)  # antes de quitar relaciones: puede quitar partes enteras

    # Relaciones de cada parte: solo las conocidas. Las imágenes, solo si se pueden leer.
    convertidas: dict[str, str] = {}
    pendientes, vistas = [principal], set()
    while pendientes:
        origen = pendientes.pop(0)
        if origen in vistas or origen not in paquete.partes:
            continue
        vistas.add(origen)
        quitadas = set()
        for r in paquete.relaciones(origen):
            conservar = r.clase in dialecto.conservadas and not r.externa and r.destino in paquete.partes
            if conservar and r.clase == "image":
                conservar = _imagen_utilizable(paquete, origen, r, convertidas)
                if not conservar:
                    avisos.add("imagenes_quitadas")
            if conservar:
                if paquete.es_xml(r.destino):
                    pendientes.append(r.destino)
                continue
            if r.clase in GRAFICOS:
                avisos.add("graficos")
            elif r.clase in COMENTARIOS:
                avisos.add("comentarios")
            elif r.clase in OBJETOS:
                avisos.add("objetos")
            quitadas.add(r.id)
            paquete.quitar_relacion(origen, r.id)
        if not paquete.es_xml(origen):
            continue
        arbol = paquete.arbol(origen)
        if quitadas:
            for e in list(arbol.iter()):
                vigente = isinstance(e.tag, str) and e.getroottree().getroot() is arbol
                if vigente and any(v in quitadas for a, v in e.attrib.items() if a.startswith(f"{{{R}}}")):
                    _quitar_referencia(e, quitadas, dialecto)
        _recortar(paquete, origen, arbol, avisos)
    for nombre in convertidas:
        paquete.borrar(nombre)
    _sin_imagenes_sueltas(paquete)
    return {"avisos": sorted(avisos), "firmado": firmado}, paquete.guardar()


def _sin_imagenes_sueltas(paquete: Paquete) -> None:
    """Quita las relaciones con imágenes que ya no usa nada, como las de lo borrado con control de cambios: si
    no, la imagen seguiría en el paquete."""
    for rels in [n for n in paquete.orden if n.endswith(".rels") and n != "_rels/.rels"]:
        carpeta, nombre = rels.rsplit("/_rels/", 1) if "/_rels/" in rels else ("", rels.split("/", 1)[1])
        origen = f"{carpeta}/{nombre.removesuffix('.rels')}" if carpeta else nombre.removesuffix(".rels")
        if origen not in paquete.partes or not paquete.es_xml(origen):
            continue
        usadas = {
            v
            for e in paquete.arbol(origen).iter()
            if isinstance(e.tag, str)
            for a, v in e.attrib.items()
            if a.startswith(f"{{{R}}}")
        }
        for r in paquete.relaciones(origen):
            if r.clase == "image" and r.id not in usadas:
                paquete.quitar_relacion(origen, r.id)


def analizar(datos: bytes, dialecto: Dialecto, preparar_) -> dict:
    """`{"paginas": n}` o `{"problema": código}`, como `motor.pdf.analizar`. Cada imagen cuenta como una
    página: se lee con OCR."""
    try:
        paquete = Paquete.abrir(datos)
        tipo = paquete.tipo(paquete.principal())
    except NoValido as e:
        return {"problema": "cifrado" if "cifrado" in str(e) else "danado"}
    if tipo not in dialecto.tipos_principal:
        return {"problema": "macros" if "macroEnabled" in tipo else "danado"}
    try:
        leido = leer(preparar_(datos)[1], dialecto)
    except (NoValido, ValueError, KeyError):
        return {"problema": "danado"}
    if not leido["texto"].strip() and not leido["imagenes"]:
        return {"problema": "vacio"}
    return {"paginas": 1 + len(leido["imagenes"])}


# --- Leer y escribir


def _propios(p, parrafo: str):
    """Los elementos del párrafo que no están dentro de otro párrafo, como el de un cuadro de texto."""
    for hijo in p:
        if hijo.tag == parrafo:
            continue
        yield hijo
        yield from _propios(hijo, parrafo)


class Texto:
    """El texto que se va formando y sus trozos que se pueden cambiar, `(elemento, atributo, inicio, fin)`."""

    def __init__(self):
        self.partes: list[str] = []
        self.trozos: list[tuple] = []
        self.largo = 0

    def anadir(self, s: str, elemento=None, atributo_=None) -> None:
        if elemento is not None:
            self.trozos.append((elemento, atributo_, self.largo, self.largo + len(s)))
        self.partes.append(s)
        self.largo += len(s)

    def parte(self, arbol, dialecto: "Dialecto") -> None:
        """Los párrafos, los textos sueltos y los atributos escritos por alguien de una parte."""
        for p in arbol.iter(dialecto._parrafo):
            for e in _propios(p, dialecto._parrafo):
                if e.tag in dialecto._textos and e.text:
                    self.anadir(e.text, e)
                elif e.tag in dialecto._separadores and local(e.getparent()) == "r":
                    self.anadir(dialecto._separadores[e.tag])
                elif e.tag in dialecto._separadores and local(e) == "br":
                    self.anadir("\n")
            self.anadir("\n")
        for etiqueta, antecesor in dialecto.sueltos:
            for e in arbol.iter(q(etiqueta)):
                if e.text and any(a.tag == q(antecesor) for a in e.iterancestors()):
                    self.anadir(e.text, e)
                    self.anadir("\n")
        for etiqueta, nombre in dialecto.atributos:
            for e in arbol.iter(q(etiqueta)):
                if valor := e.get(atributo(nombre)):
                    self.anadir(valor, e, atributo(nombre))
                    self.anadir("\n")

    def resultado(self) -> tuple[str, list[tuple]]:
        return "".join(self.partes), self.trozos


def tramos(paquete: Paquete, dialecto: Dialecto) -> tuple[str, list[tuple]]:
    """El texto y, para cada trozo que se puede cambiar, `(elemento, atributo, inicio, fin)`."""
    if dialecto.leer_propio:
        return dialecto.leer_propio(paquete)
    texto = Texto()
    for i, parte in enumerate(dialecto.contenido(paquete)):
        if i:
            texto.anadir("\n\n")
        texto.parte(paquete.arbol(parte), dialecto)
    return texto.resultado()


def imagenes(paquete: Paquete, dialecto: Dialecto) -> list[str]:
    return sorted(
        {
            r.destino
            for parte in dialecto.contenido(paquete)
            for r in paquete.relaciones(parte)
            if r.clase == "image" and not r.externa and r.destino in paquete.partes
        }
    )


def leer(datos: bytes, dialecto: Dialecto) -> dict:
    paquete = Paquete.abrir(datos)
    return {"texto": tramos(paquete, dialecto)[0], "imagenes": imagenes(paquete, dialecto)}


def imagen(datos: bytes, *, nombre: str) -> tuple[dict, bytes]:
    paquete = Paquete.abrir(datos)
    contenido = paquete.partes[nombre]
    return {"formato": formato_imagen(contenido)}, contenido


def escribir(
    datos: bytes, dialecto: Dialecto, *, tramos_: list[list], imagenes_: dict[str, str]
) -> tuple[dict, bytes]:
    """Sustituye cada `[inicio, fin, sustituto]` del texto de `leer` y pone las imágenes (en base64). Un trozo
    puede ser un elemento o algo con `text` y `get`, como una celda numérica (`motor.excel`)."""
    paquete = Paquete.abrir(datos)
    _texto, trozos = tramos(paquete, dialecto)
    nuevos: dict[int, str] = {}  # por trozo, su texto actual
    for inicio, fin, sustituto in sorted(tramos_, key=lambda t: t[0], reverse=True):
        afectados = [i for i, (_e, _a, a, b) in enumerate(trozos) if a < fin and inicio < b]
        for n, i in enumerate(afectados):
            elemento, nombre, a, b = trozos[i]
            actual = nuevos.get(i, elemento.get(nombre) if nombre else elemento.text)
            desde, hasta = max(inicio, a) - a, min(fin, b) - a
            nuevos[i] = actual[:desde] + (sustituto if n == 0 else "") + actual[hasta:]
    for i, valor in nuevos.items():
        elemento, nombre, _a, _b = trozos[i]
        if nombre:
            elemento.set(nombre, valor)
        else:
            elemento.text = valor
            if isinstance(elemento, etree._Element) and etree.QName(elemento).namespace == NS["w"]:
                elemento.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for nombre, contenido in imagenes_.items():
        if nombre not in paquete.partes:
            raise ValueError("imagen desconocida")
        paquete.poner(nombre, base64.b64decode(contenido))
    avisos = dialecto.retocar(paquete, [trozos[i][0] for i in nuevos]) if dialecto.retocar else []
    return {"avisos": sorted(set(avisos))}, paquete.guardar()


# --- Verificar

RESTOS = re.compile(
    r"(comments|people|persons/|authors|customXml|docProps|vbaProject|embeddings|revisionInfo|tags/"
    r"|externalLinks/|pivotCache|pivotTables/|connections\.xml|queryTables/|sharedStrings|revisions/|calcChain"
    r"|slicer|timeline|richData/|metadata\.xml|printerSettings)"
)


def textos(datos: bytes, dialecto: Dialecto) -> dict:
    """Todo el texto de todas las partes XML, por párrafos, con todos sus atributos, para verificarlo. Y los
    restos de lo que `preparar` quita, que no debe haber."""
    paquete = Paquete.abrir(datos)
    lugares, problemas = [("texto", tramos(paquete, dialecto)[0])], []
    for nombre in paquete.orden:
        if not paquete.es_xml(nombre) or nombre.endswith(".rels") or nombre == "[Content_Types].xml":
            continue
        arbol = paquete.arbol(nombre)
        partes = []
        for e in arbol.iter():
            if not isinstance(e.tag, str):
                partes.append(" ")
                continue
            if e.text and e.text.strip():
                partes.append(e.text)
            if local(e) in ("p", "tr", "tc", "si", "row", "pt"):
                partes.append("\n")
            # Todos los atributos: solo se buscan los valores ocultados, no se aplican las reglas.
            partes.extend(v + "\n" for v in e.attrib.values() if len(v) > 1)
        lugares.append((f"parte:{nombre}", "".join(partes)))
        problemas += [
            f"{nombre}:{n}" for n in dialecto.prohibidos if next(arbol.iter(q(n)), None) is not None
        ]
    for nombre in paquete.orden:
        if nombre.endswith(".rels"):
            for r in paquete.arbol(nombre).iter(q("pr:Relationship")):
                if r.get("TargetMode") == "External":
                    problemas.append(f"{nombre}:externa")
    problemas += [f"parte:{n}" for n in paquete.orden if RESTOS.search(n)]
    return {"lugares": lugares, "problemas": problemas}
