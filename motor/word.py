"""Documentos Word (.docx). Se ejecuta en el proceso aislado.

Se trata en cuatro pasos, como un PDF:

- `preparar` deja en el documento solo lo que se ve. Acepta el control de cambios, convierte los campos en su
  resultado y quita los comentarios, el texto oculto, las propiedades, las macros, los objetos incrustados,
  los gráficos, los vínculos y lo que no forma parte del documento. Lo que no conoce no lo conserva: se
  conservan solo las relaciones de una lista cerrada (`CONSERVADAS`).
- `leer` devuelve su texto: cuerpo, tablas, encabezados, pies, notas y cuadros de texto, y el texto
  alternativo de las imágenes. Las imágenes se leen aparte con OCR (`imagen`), como un escaneado.
- `escribir` sustituye cada tramo del texto, aunque esté repartido entre varios fragmentos con distinto
  formato, y pone las imágenes ya tachadas. El formato del resto no cambia.
- `textos` devuelve todo el texto que queda en el resultado, en todas sus partes y atributos, para verificarlo.

`leer` y `escribir` recorren el documento preparado de la misma forma: las posiciones coinciden.
"""

import base64
import io
import re

from lxml import etree
from PIL import Image

from .ooxml import NS, NoValido, Paquete, local, q

TIPOS_PRINCIPAL = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml",
)
# Relaciones que se conservan; el resto se quita con su parte y con lo que la usa.
CONSERVADAS = {
    "officeDocument",
    "styles",
    "stylesWithEffects",
    "settings",
    "webSettings",
    "fontTable",
    "font",
    "theme",
    "numbering",
    "header",
    "footer",
    "footnotes",
    "endnotes",
    "image",
}
CONTENIDO = ("document", "header", "footer", "footnotes", "endnotes")  # partes con texto, en este orden
FORMATOS_IMAGEN = {"png": "image/png", "jpeg": "image/jpeg", "tiff": "image/tiff"}

W = NS["w"]
R = NS["r"]
_P, _R, _T = q("w:p"), q("w:r"), q("w:t")

# Atributos con texto que alguien ha escrito: el texto alternativo y el nombre de las imágenes y los títulos de
# las tablas. Se leen y se tratan como el resto del texto.
ATRIBUTOS = [
    ("wp:docPr", "descr"),
    ("wp:docPr", "title"),
    ("wp:docPr", "name"),
    ("pic:cNvPr", "descr"),
    ("pic:cNvPr", "title"),
    ("pic:cNvPr", "name"),
    ("v:shape", "alt"),
    ("v:imagedata", "o:title"),
    ("w:tblCaption", "w:val"),
    ("w:tblDescription", "w:val"),
]


def _attr(nombre: str) -> str:
    return q(nombre) if ":" in nombre else nombre


# --- Preparar


def _quitar(e) -> None:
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


def _desenvolver(e) -> None:
    """Sustituye el elemento por sus hijos."""
    padre = e.getparent()
    if padre is None:
        return
    i = padre.index(e)
    for hijo in list(e):
        padre.insert(i, hijo)
        i += 1
    _quitar(e)


def _activo(e) -> bool:
    """Una propiedad booleana de WordprocessingML: activa salvo `w:val` falso."""
    return e.get(q("w:val"), "true").lower() not in ("0", "false", "off")


def _estilos_ocultos(paquete: Paquete, estilos: str | None) -> set[str]:
    if not estilos:
        return set()
    arbol = paquete.arbol(estilos)
    base, ocultos = {}, set()
    for s in arbol.iter(q("w:style")):
        nombre = s.get(q("w:styleId"), "")
        b = s.find(q("w:basedOn"))
        base[nombre] = b.get(q("w:val")) if b is not None else None
        for v in s.iter(q("w:vanish"), q("w:specVanish"), q("w:webHidden")):
            if _activo(v):
                ocultos.add(nombre)
    # Ningún estilo oculta ya nada, tampoco los de por defecto: lo que ocultaban se quita del contenido.
    for v in list(arbol.iter(q("w:vanish"), q("w:specVanish"), q("w:webHidden"))):
        _quitar(v)
    # También los que heredan de uno oculto.
    for nombre in list(base):
        visto, actual = set(), nombre
        while actual and actual not in visto:
            if actual in ocultos:
                ocultos.add(nombre)
                break
            visto.add(actual)
            actual = base.get(actual)
    return ocultos


def _oculto(run, ocultos: set[str]) -> bool:
    rpr = run.find(q("w:rPr"))
    if rpr is None:
        return False
    for v in rpr.iter(q("w:vanish"), q("w:specVanish"), q("w:webHidden")):
        if _activo(v):
            return True
    estilo = rpr.find(q("w:rStyle"))
    return estilo is not None and estilo.get(q("w:val")) in ocultos


def _cambios(arbol, avisos: set) -> None:
    """Acepta el control de cambios: lo borrado desaparece y lo insertado queda como texto normal."""
    borrados = [
        "w:del",
        "w:moveFrom",
        "w:rPrChange",
        "w:pPrChange",
        "w:sectPrChange",
        "w:tblPrChange",
        "w:tblPrExChange",
        "w:tcPrChange",
        "w:trPrChange",
        "w:tblGridChange",
        "w:numberingChange",
        "w:cellDel",
        "w:cellMerge",
        "w:moveFromRangeStart",
        "w:moveFromRangeEnd",
        "w:moveToRangeStart",
        "w:moveToRangeEnd",
        "w:customXmlDelRangeStart",
        "w:customXmlDelRangeEnd",
        "w:customXmlInsRangeStart",
        "w:customXmlInsRangeEnd",
        "w:customXmlMoveFromRangeStart",
        "w:customXmlMoveFromRangeEnd",
        "w:customXmlMoveToRangeStart",
        "w:customXmlMoveToRangeEnd",
        "w:delText",
        "w:delInstrText",
    ]
    for nombre in borrados:
        for e in list(arbol.iter(q(nombre))):
            avisos.add("cambios")
            _quitar(e)
    # Una fila borrada con control de cambios lleva `w:del` en sus propiedades: ya se ha quitado la marca, pero
    # la fila tiene que desaparecer. Lo mismo un párrafo cuyo contenido era todo borrado se queda vacío.
    for nombre in ("w:ins", "w:moveTo", "w:cellIns"):
        for e in list(arbol.iter(q(nombre))):
            avisos.add("cambios")
            if local(e.getparent()) in ("rPr", "trPr", "tcPr"):
                _quitar(e)  # marca de un párrafo, una fila o una celda insertados
            else:
                _desenvolver(e)


def _campos(arbol, avisos: set) -> None:
    """Cada campo queda como su resultado: la instrucción puede contener datos, como una dirección de correo."""
    for e in list(arbol.iter(q("w:fldSimple"))):
        avisos.add("campos")
        _desenvolver(e)
    tipos = [f.get(q("w:fldCharType")) for f in arbol.iter(q("w:fldChar"))]
    abiertos = 0
    for t in tipos:
        abiertos += {"begin": 1, "end": -1}.get(t, 0)
        if abiertos < 0:
            break
    if abiertos:
        raise NoValido(
            "campos mal formados"
        )  # sin su final, la instrucción se comería el resto del documento
    pila: list[str] = []  # «instruccion» o «resultado», por cada campo abierto
    for run in list(arbol.iter(_R)):
        for hijo in list(run):
            if hijo.tag == q("w:fldChar"):
                tipo = hijo.get(q("w:fldCharType"))
                if tipo == "begin":
                    pila.append("instruccion")
                    avisos.add("campos")
                elif tipo == "separate" and pila:
                    pila[-1] = "resultado"
                elif tipo == "end" and pila:
                    pila.pop()
                run.remove(hijo)
            elif hijo.tag == q("w:instrText") or (
                pila and pila[-1] == "instruccion" and local(hijo) != "rPr"
            ):
                run.remove(hijo)
        if not [h for h in run if local(h) != "rPr"]:
            _quitar(run)


def _limpiar_contenido(arbol, ocultos: set[str], avisos: set) -> None:
    _cambios(arbol, avisos)
    _campos(arbol, avisos)
    for nombre in ("w:commentRangeStart", "w:commentRangeEnd", "w:commentReference"):
        for e in list(arbol.iter(q(nombre))):
            avisos.add("comentarios")
            _quitar(e)
    for nombre in (
        "w:bookmarkStart",
        "w:bookmarkEnd",
        "w:proofErr",
        "w:permStart",
        "w:permEnd",
        "w:smartTagPr",
    ):
        for e in list(arbol.iter(q(nombre))):
            _quitar(e)
    for nombre in ("w:hyperlink", "w:smartTag", "w:customXml"):
        for e in list(arbol.iter(q(nombre))):
            _desenvolver(e)
    for sdt in list(arbol.iter(q("w:sdt"))):
        contenido = sdt.find(q("w:sdtContent"))
        if contenido is not None:
            _desenvolver(contenido)
        for e in list(sdt):
            if local(e) in ("sdtPr", "sdtEndPr"):
                sdt.remove(e)
        _desenvolver(sdt)
    for run in list(arbol.iter(_R)):
        if _oculto(run, ocultos):
            avisos.add("oculto")
            _quitar(run)
    for p in list(arbol.iter(_P)):
        estilo = p.find(f"{q('w:pPr')}/{q('w:pStyle')}")
        if estilo is not None and estilo.get(q("w:val")) in ocultos:
            avisos.add("oculto")
            for run in p.findall(_R):
                _quitar(run)
    # Las marcas de párrafo ocultas dejan de serlo.
    for v in list(arbol.iter(q("w:vanish"), q("w:specVanish"), q("w:webHidden"))):
        _quitar(v)
    for e in list(
        arbol.iter(q("w:altChunk"), q("w:subDoc"), q("w:control"), q("w:object"), q("w:objectEmbed"))
    ):
        avisos.add("objetos")
        _quitar(e)
    for e in list(arbol.iter(q("a:hlinkClick"), q("a:hlinkHover"), q("a:hlinkMouseOver"))):
        _quitar(e)


def _sin_rsid(arbol) -> None:
    """Los identificadores de sesión de edición permiten relacionar documentos de un mismo autor."""
    for e in arbol.iter():
        for a in [a for a in e.attrib if a.startswith(f"{{{W}}}rsid")]:
            del e.attrib[a]


def _ajustes(paquete: Paquete, ajustes: str | None) -> None:
    if not ajustes:
        return
    arbol = paquete.arbol(ajustes)
    fuera = (
        "rsids",
        "docVars",
        "attachedTemplate",
        "mailMerge",
        "trackRevisions",
        "attachedSchema",
        "saveThroughXslt",
        "documentProtection",
        "writeProtection",
    )
    for e in list(arbol):
        if local(e) in fuera:
            arbol.remove(e)
    # Que Word no vuelva a guardar el autor ni las fechas si alguien edita el resultado.
    for nombre in ("removeDateAndTime", "removePersonalInformation"):
        if arbol.find(q(f"w:{nombre}")) is None:
            arbol.insert(0, etree.Element(q(f"w:{nombre}")))


def _formato_imagen(datos: bytes) -> str | None:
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


def _a_png(datos: bytes) -> bytes:
    img = Image.open(io.BytesIO(datos))
    img.load()
    salida = io.BytesIO()
    img.convert("RGBA" if "transparency" in img.info or img.mode in ("RGBA", "LA", "P") else "RGB").save(
        salida, "PNG"
    )
    return salida.getvalue()


def _quitar_referencia(e, quitadas: set[str]) -> None:
    """Quita lo que usa una relación que ya no existe."""
    nombre = local(e)
    if nombre == "svgBlip":  # la versión vectorial de una imagen: queda la normal
        _quitar(e.getparent())
        return
    if nombre == "blip" and e.get(q("r:embed")) and e.get(q("r:embed")) not in quitadas:
        del e.attrib[q("r:link")]  # solo era un vínculo a la imagen original
        return
    for antecesor in e.iterancestors():
        if local(antecesor) in ("drawing", "pict", "object") and etree.QName(antecesor).namespace == W:
            _quitar(antecesor)
            return
    if nombre == "hyperlink":
        _desenvolver(e)
    else:
        _quitar(e)


def _imagen_utilizable(paquete: Paquete, origen: str, r, convertidas: dict[str, str]) -> bool:
    """La imagen se puede leer con OCR, quizá tras pasarla a PNG."""
    if r.destino in convertidas:
        paquete.cambiar_destino(origen, r.id, convertidas[r.destino])
        return True
    datos = paquete.partes[r.destino]
    if _formato_imagen(datos):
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


def preparar(datos: bytes) -> tuple[dict, bytes]:
    """El documento con solo su contenido visible y lo que se ha quitado, como avisos."""
    paquete = Paquete.abrir(datos)
    principal = paquete.principal()
    tipo = paquete.tipo(principal)
    if tipo not in TIPOS_PRINCIPAL:
        raise NoValido("con macros" if "macroEnabled" in tipo else "no es un documento de Word")
    avisos: set[str] = set()
    firmado = False

    # Del paquete se quitan las propiedades, la miniatura y las firmas.
    for r in paquete.relaciones(""):
        if r.destino != principal:
            firmado = firmado or "signature" in r.tipo
            paquete.quitar_relacion("", r.id)
            if not r.externa:
                paquete.borrar(r.destino)

    contenido = _contenido(paquete)
    estilos = next((r.destino for r in paquete.relaciones(principal) if r.clase == "styles"), None)
    ajustes = next((r.destino for r in paquete.relaciones(principal) if r.clase == "settings"), None)
    ocultos = _estilos_ocultos(paquete, estilos)
    _ajustes(paquete, ajustes)
    convertidas: dict[str, str] = {}

    # Relaciones de cada parte: solo las conocidas. Las imágenes, solo si se pueden leer.
    pendientes, vistas = [principal], set()
    while pendientes:
        origen = pendientes.pop(0)
        if origen in vistas or origen not in paquete.partes:
            continue
        vistas.add(origen)
        quitadas = set()
        for r in paquete.relaciones(origen):
            conservar = r.clase in CONSERVADAS and not r.externa and r.destino in paquete.partes
            if conservar and r.clase == "image":
                conservar = _imagen_utilizable(paquete, origen, r, convertidas)
                if not conservar:
                    avisos.add("imagenes_quitadas")
            if conservar:
                if paquete.es_xml(r.destino):
                    pendientes.append(r.destino)
                continue
            if r.clase in ("chart", "diagramData", "diagramLayout", "diagramQuickStyle", "diagramColors"):
                avisos.add("graficos")
            elif r.clase in ("comments", "commentsExtended", "commentsIds", "commentsExtensible", "people"):
                avisos.add("comentarios")
            elif r.clase in ("oleObject", "package", "control", "aFChunk", "subDocument", "vbaProject"):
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
                    _quitar_referencia(e, quitadas)
        if origen in contenido:
            _limpiar_contenido(arbol, ocultos, avisos)
    for nombre in convertidas:
        paquete.borrar(nombre)
    for nombre in list(paquete.orden):
        if nombre in paquete.partes and paquete.es_xml(nombre) and not nombre.endswith(".rels"):
            _sin_rsid(paquete.arbol(nombre))
    info = {"avisos": sorted(avisos), "firmado": firmado}
    return info, paquete.guardar()


def analizar(datos: bytes) -> dict:
    """`{"paginas": n}` o `{"problema": código}`, como `motor.pdf.analizar`. Cada imagen cuenta como una
    página: se lee con OCR."""
    try:
        paquete = Paquete.abrir(datos)
        tipo = paquete.tipo(paquete.principal())
    except NoValido as e:
        return {"problema": "cifrado" if "cifrado" in str(e) else "danado"}
    if tipo not in TIPOS_PRINCIPAL:
        return {"problema": "macros" if "macroEnabled" in tipo else "danado"}
    try:
        leido = leer(preparar(datos)[1])
    except (NoValido, ValueError, KeyError):
        return {"problema": "danado"}
    if not leido["texto"].strip() and not leido["imagenes"]:
        return {"problema": "vacio"}
    return {"paginas": 1 + len(leido["imagenes"])}


# --- Leer y escribir


def _contenido(paquete: Paquete) -> list[str]:
    principal = paquete.principal()
    partes = [principal]
    for clase in CONTENIDO[1:]:
        partes += [
            r.destino
            for r in paquete.relaciones(principal)
            if r.clase == clase and not r.externa and r.destino in paquete.partes
        ]
    return partes


def _propios(p):
    """Los elementos del párrafo que no están dentro de otro párrafo, como el de un cuadro de texto."""
    for hijo in p:
        if hijo.tag == _P:
            continue
        yield hijo
        yield from _propios(hijo)


_SEPARADORES = {q("w:tab"): "\t", q("w:br"): "\n", q("w:cr"): "\n", q("w:noBreakHyphen"): "-"}


def _tramos(paquete: Paquete) -> tuple[str, list[tuple]]:
    """El texto y, para cada trozo que se puede cambiar, `(elemento, atributo, inicio, fin)`."""
    texto: list[str] = []
    tramos: list[tuple] = []
    largo = 0

    def anadir(s: str, elemento=None, atributo=None):
        nonlocal largo
        if elemento is not None:
            tramos.append((elemento, atributo, largo, largo + len(s)))
        texto.append(s)
        largo += len(s)

    for i, parte in enumerate(_contenido(paquete)):
        if i:
            anadir("\n\n")
        arbol = paquete.arbol(parte)
        for p in arbol.iter(_P):
            for e in _propios(p):
                if e.tag == _T and e.text:
                    anadir(e.text, e)
                elif e.tag in _SEPARADORES and local(e.getparent()) == "r":
                    anadir(_SEPARADORES[e.tag])
            anadir("\n")
        for etiqueta, atributo in ATRIBUTOS:
            for e in arbol.iter(q(etiqueta)):
                if valor := e.get(_attr(atributo)):
                    anadir(valor, e, _attr(atributo))
                    anadir("\n")
    return "".join(texto), tramos


def leer(datos: bytes) -> dict:
    paquete = Paquete.abrir(datos)
    texto = _tramos(paquete)[0]
    imagenes = sorted(
        {
            r.destino
            for parte in _contenido(paquete)
            for r in paquete.relaciones(parte)
            if r.clase == "image" and not r.externa and r.destino in paquete.partes
        }
    )
    return {"texto": texto, "imagenes": imagenes}


def imagen(datos: bytes, *, nombre: str) -> tuple[dict, bytes]:
    paquete = Paquete.abrir(datos)
    contenido = paquete.partes[nombre]
    return {"formato": _formato_imagen(contenido)}, contenido


def escribir(datos: bytes, *, tramos: list[list], imagenes: dict[str, str]) -> tuple[dict, bytes]:
    """Sustituye cada `[inicio, fin, sustituto]` del texto de `leer` y pone las imágenes (en base64)."""
    paquete = Paquete.abrir(datos)
    _texto, trozos = _tramos(paquete)
    nuevos: dict[int, str] = {}  # por trozo, su texto actual
    for inicio, fin, sustituto in sorted(tramos, key=lambda t: t[0], reverse=True):
        afectados = [i for i, (_e, _a, a, b) in enumerate(trozos) if a < fin and inicio < b]
        if not afectados:
            continue
        for n, i in enumerate(afectados):
            _e, _a, a, b = trozos[i]
            actual = nuevos.get(i, _valor(trozos[i]))
            desde, hasta = max(inicio, a) - a, min(fin, b) - a
            nuevos[i] = actual[:desde] + (sustituto if n == 0 else "") + actual[hasta:]
    for i, valor in nuevos.items():
        elemento, atributo, _a, _b = trozos[i]
        if atributo:
            elemento.set(atributo, valor)
        else:
            elemento.text = valor
            elemento.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for nombre, contenido in imagenes.items():
        if nombre not in paquete.partes:
            raise ValueError("imagen desconocida")
        paquete.poner(nombre, base64.b64decode(contenido))
    for parte in _contenido(paquete):
        paquete.arbol(parte)  # se escribe la versión modificada
    return {}, paquete.guardar()


def _valor(trozo) -> str:
    elemento, atributo, _a, _b = trozo
    return elemento.get(atributo) if atributo else elemento.text


# --- Verificar

# Restos que no puede tener un documento preparado.
PROHIBIDOS = [
    "w:del",
    "w:ins",
    "w:moveFrom",
    "w:moveTo",
    "w:delText",
    "w:instrText",
    "w:fldSimple",
    "w:fldChar",
    "w:vanish",
    "w:specVanish",
    "w:commentReference",
    "w:object",
    "w:altChunk",
    "w:hyperlink",
]


def textos(datos: bytes) -> dict:
    """Todo el texto de todas las partes XML, por párrafos, y los atributos con texto, para verificarlo. Y los
    restos de lo que `preparar` quita, que no debe haber."""
    paquete = Paquete.abrir(datos)
    lugares, problemas = [], []
    texto, _trozos = _tramos(paquete)
    lugares.append(("texto", texto))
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
            if local(e) in ("p", "tr", "tc", "si", "row") or e.tag == _P:
                partes.append("\n")
            # Todos los atributos: solo se buscan los valores ocultados, no se aplican las reglas.
            partes.extend(v + "\n" for v in e.attrib.values() if len(v) > 1)
        lugares.append((f"parte:{nombre}", "".join(partes)))
        problemas += [f"{nombre}:{n}" for n in PROHIBIDOS if next(arbol.iter(q(n)), None) is not None]
    for nombre in paquete.orden:
        if nombre.endswith(".rels"):
            for r in paquete.arbol(nombre).iter(q("pr:Relationship")):
                if r.get("TargetMode") == "External":
                    problemas.append(f"{nombre}:externa")
    restos = [
        n
        for n in paquete.orden
        if re.search(r"(comments|people|customXml|docProps|vbaProject|embeddings)", n)
    ]
    problemas += [f"parte:{n}" for n in restos]
    return {"lugares": lugares, "problemas": problemas}
