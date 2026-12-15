"""Documentos Word (.docx). Se ejecuta en el proceso aislado.

El tratamiento común está en `motor.ofimatica`. Lo propio de Word, en `preparar`: acepta el control de cambios,
convierte los campos en su resultado, quita los comentarios, el texto oculto (directo o por estilo), los
marcadores, los permisos, los identificadores de edición (`rsid`) y, de los ajustes, las variables, la
plantilla adjunta y la combinación de correspondencia.

Se leen el cuerpo, las tablas, los encabezados, los pies, las notas, los cuadros de texto y el texto
alternativo de las imágenes y los títulos de las tablas.
"""

from lxml import etree

from . import ofimatica
from .ofimatica import desenvolver, quitar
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

W = NS["w"]
_P, _R = q("w:p"), q("w:r")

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
        quitar(v)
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
            quitar(e)
    # Una fila borrada con control de cambios lleva `w:del` en sus propiedades: ya se ha quitado la marca, pero
    # la fila tiene que desaparecer. Lo mismo un párrafo cuyo contenido era todo borrado se queda vacío.
    for nombre in ("w:ins", "w:moveTo", "w:cellIns"):
        for e in list(arbol.iter(q(nombre))):
            avisos.add("cambios")
            if local(e.getparent()) in ("rPr", "trPr", "tcPr"):
                quitar(e)  # marca de un párrafo, una fila o una celda insertados
            else:
                desenvolver(e)


def _campos(arbol, avisos: set) -> None:
    """Cada campo queda como su resultado: la instrucción puede contener datos, como una dirección de correo."""
    for e in list(arbol.iter(q("w:fldSimple"))):
        avisos.add("campos")
        desenvolver(e)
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
            quitar(run)


def _limpiar_contenido(arbol, ocultos: set[str], avisos: set) -> None:
    _cambios(arbol, avisos)
    _campos(arbol, avisos)
    for nombre in ("w:commentRangeStart", "w:commentRangeEnd", "w:commentReference"):
        for e in list(arbol.iter(q(nombre))):
            avisos.add("comentarios")
            quitar(e)
    for nombre in (
        "w:bookmarkStart",
        "w:bookmarkEnd",
        "w:proofErr",
        "w:permStart",
        "w:permEnd",
        "w:smartTagPr",
    ):
        for e in list(arbol.iter(q(nombre))):
            quitar(e)
    for nombre in ("w:hyperlink", "w:smartTag", "w:customXml"):
        for e in list(arbol.iter(q(nombre))):
            desenvolver(e)
    for sdt in list(arbol.iter(q("w:sdt"))):
        contenido = sdt.find(q("w:sdtContent"))
        if contenido is not None:
            desenvolver(contenido)
        for e in list(sdt):
            if local(e) in ("sdtPr", "sdtEndPr"):
                sdt.remove(e)
        desenvolver(sdt)
    for run in list(arbol.iter(_R)):
        if _oculto(run, ocultos):
            avisos.add("oculto")
            quitar(run)
    for p in list(arbol.iter(_P)):
        estilo = p.find(f"{q('w:pPr')}/{q('w:pStyle')}")
        if estilo is not None and estilo.get(q("w:val")) in ocultos:
            avisos.add("oculto")
            for run in p.findall(_R):
                quitar(run)
    # Las marcas de párrafo ocultas dejan de serlo.
    for v in list(arbol.iter(q("w:vanish"), q("w:specVanish"), q("w:webHidden"))):
        quitar(v)
    for e in list(
        arbol.iter(q("w:altChunk"), q("w:subDoc"), q("w:control"), q("w:object"), q("w:objectEmbed"))
    ):
        avisos.add("objetos")
        quitar(e)
    for e in list(arbol.iter(q("a:hlinkClick"), q("a:hlinkHover"), q("a:hlinkMouseOver"))):
        quitar(e)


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


def _limpiar(paquete: Paquete, avisos: set) -> None:
    principal = paquete.principal()
    estilos = next((r.destino for r in paquete.relaciones(principal) if r.clase == "styles"), None)
    ajustes = next((r.destino for r in paquete.relaciones(principal) if r.clase == "settings"), None)
    ocultos = _estilos_ocultos(paquete, estilos)
    _ajustes(paquete, ajustes)
    for parte in _contenido(paquete):
        _limpiar_contenido(paquete.arbol(parte), ocultos, avisos)
    for nombre in list(paquete.orden):
        if paquete.es_xml(nombre) and not nombre.endswith(".rels"):
            _sin_rsid(paquete.arbol(nombre))


DIALECTO = ofimatica.Dialecto(
    nombre="Word",
    tipos_principal=TIPOS_PRINCIPAL,
    conservadas=CONSERVADAS,
    contenido=_contenido,
    parrafo="w:p",
    textos=("w:t",),
    separadores={"w:tab": "\t", "w:br": "\n", "w:cr": "\n", "w:noBreakHyphen": "-"},
    atributos=ATRIBUTOS,
    contenedores=("w:drawing", "w:pict", "w:object"),
    prohibidos=PROHIBIDOS,
    limpiar=_limpiar,
)


def preparar(datos: bytes) -> tuple[dict, bytes]:
    """El documento con solo su contenido visible y lo que se ha quitado, como avisos."""
    return ofimatica.preparar(datos, DIALECTO)


def analizar(datos: bytes) -> dict:
    return ofimatica.analizar(datos, DIALECTO, preparar)


def leer(datos: bytes) -> dict:
    return ofimatica.leer(datos, DIALECTO)


imagen = ofimatica.imagen


def escribir(datos: bytes, *, tramos: list[list], imagenes: dict[str, str]) -> tuple[dict, bytes]:
    return {}, ofimatica.escribir(datos, DIALECTO, tramos_=tramos, imagenes_=imagenes)


def textos(datos: bytes) -> dict:
    return ofimatica.textos(datos, DIALECTO)
