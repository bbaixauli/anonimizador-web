"""Hojas de cálculo Excel (.xlsx). Se ejecuta en el proceso aislado.

El tratamiento común está en `motor.ofimatica`. Lo propio de Excel:

- **Hojas ocultas:** se quitan, como las diapositivas ocultas: lo que no se ve no debe quedar en el fichero. Las
  filas y columnas ocultas se muestran: su contenido se trata como el resto.
- **Fórmulas:** se cambian por su último resultado, que se trata como cualquier otro valor. Una fórmula puede
  contener datos (`="Ana "&A1`), reconstruirlos a partir de otras celdas o recalcularse con el valor original;
  sin fórmulas, nada permite recuperarlos. Se avisa siempre, y aparte si alguna tenía datos en su resultado.
  Por lo mismo, se quitan los nombres definidos, las validaciones de datos, el formato condicional, los
  escenarios y los vínculos.
- **Textos compartidos:** cada celda pasa a llevar su propio texto (`inlineStr`). Así cada aparición se puede
  tratar por separado, y la tabla compartida, que se queda con todos los textos, desaparece.
- **Lo que guarda copias de los datos:** se quitan las tablas dinámicas y sus cachés, los vínculos a otros
  libros (con sus valores en caché), las conexiones externas y sus consultas, los comentarios, las
  segmentaciones, el historial de cambios de un libro compartido, los datos enriquecidos y la ruta del fichero.
- **Gráficos:** sus datos pasan a ser fijos (los valores en caché), sin referencias a las hojas.
- **Lectura:** hoja a hoja, cada una con su nombre, sus celdas fila a fila y, delante de cada valor, la
  cabecera de su columna como contexto («DNI: 99000001H»). Las celdas numéricas se leen como se ven: una
  fecha, como fecha. Después, los encabezados y pies de página, las formas, los gráficos y los SmartArt.
- **Tras sustituir:** los nombres de hoja se ajustan a lo que admite Excel, y los nombres de las columnas de
  cada tabla, a su cabecera.
"""

import copy
import datetime
import re

from lxml import etree

from . import ofimatica
from .ooxml import NS, NoValido, Paquete, local, q

TIPOS_PRINCIPAL = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
)
CONSERVADAS = {
    "officeDocument",
    "worksheet",
    "chartsheet",
    "styles",
    "theme",
    "drawing",
    "image",
    "table",
    "chart",
    "chartStyle",
    "chartColorStyle",
    "chartUserShapes",
    "diagramData",
    "diagramLayout",
    "diagramQuickStyle",
    "diagramColors",
    "diagramDrawing",
}
HOJAS = ("worksheet", "chartsheet")
CON_TEXTO = ("chart", "chartUserShapes", "diagramData", "diagramDrawing")
# Lo que se quita, con su aviso: guardan copias de los datos o los ponen a la vista de otra forma.
AVISOS_RELACION = {
    "pivotTable": "tablas_dinamicas",
    "pivotCacheDefinition": "tablas_dinamicas",
    "externalLink": "vinculos_externos",
    "connections": "conexiones",
    "queryTable": "conexiones",
    "threadedComment": "comentarios",
    "person": "comentarios",
    "revisionHeaders": "cambios",
    "ctrlProp": "objetos",
}
# Del libro y de cada hoja se quita lo que puede contener datos o fórmulas y no es imprescindible.
QUITAR_LIBRO = (
    "definedNames",
    "fileSharing",  # el nombre de quien lo reservó
    "customWorkbookViews",  # vistas con el nombre de su autor
    "externalReferences",
    "pivotCaches",
    "smartTagPr",
    "smartTagTypes",
    "webPublishing",
    "webPublishObjects",
    "extLst",
)
QUITAR_HOJA = (
    "dataValidations",
    "conditionalFormatting",
    "hyperlinks",
    "scenarios",
    "customSheetViews",
    "smartTags",
    "protectedRanges",
    "dataConsolidate",
    "oleObjects",
    "controls",
    "webPublishItems",
    "extLst",
)
QUITAR_TABLA = ("calculatedColumnFormula", "totalsRowFormula", "xmlColumnPr", "extLst")
# Para saber, al sustituir, qué celdas tenían una fórmula. Se quita antes de guardar el resultado.
MARCA = "{urn:anonimizador:excel}formula"
TIPO_GRAFICO = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"

# Formatos de número de fecha que trae Excel (los de solo hora no cuentan: no son una fecha).
FECHAS_INCORPORADAS = {14, 15, 16, 17, 22, *range(27, 37), *range(50, 59)}
HORAS_INCORPORADAS = {22}
MAXIMO_CABECERA = 40
NO_PERMITIDOS_HOJA = str.maketrans({"[": "(", "]": ")", ":": "-", "*": "-", "?": "-", "/": "-", "\\": "-"})


def _x(nombre: str) -> str:
    return f"{{{NS['x']}}}{nombre}"


def _destinos(paquete: Paquete, origen: str, clases) -> list[str]:
    return [
        r.destino
        for r in paquete.relaciones(origen)
        if r.clase in clases and not r.externa and r.destino in paquete.partes
    ]


def _hojas(paquete: Paquete) -> list[tuple[object, str]]:
    """Cada hoja del libro, en su orden: su elemento en el libro y su parte."""
    principal = paquete.principal()
    relaciones = {r.id: r for r in paquete.relaciones(principal)}
    salida = []
    for hoja in paquete.arbol(principal).iter(_x("sheet")):
        r = relaciones.get(hoja.get(q("r:id")))
        if r and not r.externa and r.destino in paquete.partes and r.clase in HOJAS:
            salida.append((hoja, r.destino))
    return salida


def _dibujos(paquete: Paquete, hoja: str) -> list[str]:
    """Las partes con texto que cuelgan de una hoja: sus dibujos y lo que contienen."""
    partes = []
    for dibujo in _destinos(paquete, hoja, ("drawing",)):
        partes.append(dibujo)
        for parte in _destinos(paquete, dibujo, CON_TEXTO):
            partes += [parte, *_destinos(paquete, parte, ("chartUserShapes",))]
    return list(dict.fromkeys(partes))


def _contenido(paquete: Paquete) -> list[str]:
    partes = [paquete.principal()]
    for _elemento, hoja in _hojas(paquete):
        partes += [hoja, *_dibujos(paquete, hoja)]
    return list(dict.fromkeys(partes))


# --- Preparar


def _limpiar(paquete: Paquete, avisos: set) -> None:
    principal = paquete.principal()
    libro = paquete.arbol(principal)
    if etree.QName(libro).namespace != NS["x"]:
        raise NoValido("libro en formato estricto")
    for r in paquete.relaciones(principal):
        if r.clase in AVISOS_RELACION:
            avisos.add(AVISOS_RELACION[r.clase])
    _quitar_hojas_ocultas(paquete, libro, avisos)
    nombres = libro.find(_x("definedNames"))
    if nombres is not None and any(not n.get("name", "").startswith("_xlnm.") for n in nombres):
        avisos.add("nombres")
    for nombre in QUITAR_LIBRO:
        for e in list(libro.iter(_x(nombre))):
            ofimatica.quitar(e)
    for e in list(libro.iter("{*}absPath")):  # la carpeta donde se guardó: puede llevar el nombre de usuario
        alternativa = next((a for a in e.iterancestors() if a.tag == q("mc:AlternateContent")), e)
        ofimatica.quitar(alternativa)
    for vista in libro.iter(_x("workbookView")):
        for atributo in ("activeTab", "firstSheet"):
            vista.attrib.pop(atributo, None)

    compartidos = _textos_compartidos(paquete, principal)
    formulas = False
    for _elemento, hoja in _hojas(paquete):
        arbol = paquete.arbol(hoja)
        for r in paquete.relaciones(hoja):
            if r.clase in AVISOS_RELACION:
                avisos.add(AVISOS_RELACION[r.clase])
        formulas |= _limpiar_hoja(arbol, compartidos, avisos)
        for tabla in _destinos(paquete, hoja, ("table",)):
            _limpiar_tabla(paquete.arbol(tabla))
    if formulas:
        avisos.add("formulas")
    for nombre in [n for n in paquete.orden if paquete.tipo(n) == TIPO_GRAFICO]:
        _datos_fijos(paquete.arbol(nombre))


def _quitar_hojas_ocultas(paquete: Paquete, libro, avisos: set) -> None:
    principal = paquete.principal()
    relaciones = {r.id: r for r in paquete.relaciones(principal)}
    for hoja in list(libro.iter(_x("sheet"))):
        if hoja.get("state") in ("hidden", "veryHidden"):
            avisos.add("hojas_ocultas")
            r = relaciones.get(hoja.get(q("r:id")))
            ofimatica.quitar(hoja)
            if r:
                paquete.quitar_relacion(principal, r.id)
                if not r.externa:
                    paquete.borrar(r.destino)
    if next(libro.iter(_x("sheet")), None) is None:
        raise NoValido("sin hojas visibles")


def _textos_compartidos(paquete: Paquete, principal: str) -> list:
    """Los textos compartidos, que se quitan del paquete: cada celda llevará el suyo."""
    salida = []
    for r in paquete.relaciones(principal):
        if r.clase == "sharedStrings":
            if not r.externa and r.destino in paquete.partes:
                salida = list(paquete.arbol(r.destino).iter(_x("si")))
                paquete.borrar(r.destino)
            paquete.quitar_relacion(principal, r.id)
    return salida


def _texto_en_celda(c, texto: str) -> None:
    """Deja en la celda solo este texto, como texto propio."""
    for hijo in list(c):
        c.remove(hijo)
    c.set("t", "inlineStr")
    t = etree.SubElement(etree.SubElement(c, _x("is")), _x("t"))
    t.text = texto
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _limpiar_hoja(arbol, compartidos: list, avisos: set) -> bool:
    """Devuelve si había fórmulas."""
    formulas = False
    for nombre in QUITAR_HOJA:
        for e in list(arbol.iter(_x(nombre))):
            ofimatica.quitar(e)
    for filtro in arbol.iter(_x("autoFilter")):  # los valores por los que se filtra
        for e in list(filtro):
            ofimatica.quitar(e)
    for e in list(arbol.iter(_x("sortState"))):
        ofimatica.quitar(e)
    for e in arbol.iter(_x("row"), _x("col")):
        if e.get("hidden") in ("1", "true"):
            del e.attrib["hidden"]
            avisos.add("filas_ocultas")
    for c in arbol.iter(_x("c")):
        for atributo in ("vm", "cm"):  # datos enriquecidos, que se quitan
            c.attrib.pop(atributo, None)
        f = c.find(_x("f"))
        if f is not None:
            formulas = True
            c.remove(f)
            c.set(MARCA, "1")
        tipo, v = c.get("t"), c.find(_x("v"))
        if tipo == "s":
            try:
                si = compartidos[int(v.text)]
            except (AttributeError, TypeError, ValueError, IndexError) as e:
                raise NoValido("texto compartido inexistente") from e
            nuevo = copy.deepcopy(si)
            nuevo.tag = _x("is")
            c.remove(v)
            c.append(nuevo)
            c.set("t", "inlineStr")
        elif tipo == "str":  # resultado de texto de una fórmula
            _texto_en_celda(c, (v.text or "") if v is not None else "")
        elif f is not None and v is None:
            c.attrib.pop("t", None)  # nunca se calculó: queda vacía
        for e in list(c.iter(_x("rPh"), _x("phoneticPr"))):  # la lectura fonética repite el texto
            ofimatica.quitar(e)
    return formulas


def _limpiar_tabla(tabla) -> None:
    for nombre in QUITAR_TABLA:
        for e in list(tabla.iter(_x(nombre))):
            ofimatica.quitar(e)
    for filtro in tabla.iter(_x("autoFilter")):
        for e in list(filtro):
            ofimatica.quitar(e)
    for e in list(tabla.iter(_x("sortState"))):
        ofimatica.quitar(e)
    for atributo in ("connectionId", "tableType"):
        tabla.attrib.pop(atributo, None)
    for columna in tabla.iter(_x("tableColumn")):
        for atributo in ("uniqueName", "queryTableFieldId", "totalsRowLabel", "totalsRowFunction"):
            columna.attrib.pop(atributo, None)
    # El nombre de la tabla lo escribe alguien y debe ser un identificador único: se cambia por uno neutro.
    numero = tabla.get("id", "1")
    tabla.set("name", f"Tabla{numero}")
    tabla.set("displayName", f"Tabla{numero}")


def _datos_fijos(grafico) -> None:
    """Los datos del gráfico pasan a ser fijos: sus valores en caché, sin referencias a las hojas."""
    c = NS["c"]
    for e in list(grafico.iter("{*}extLst", f"{{{c}}}pivotSource")):
        ofimatica.quitar(e)
    for ref in list(grafico.iter(f"{{{c}}}strRef", f"{{{c}}}numRef", f"{{{c}}}multiLvlStrRef")):
        padre = ref.getparent()
        if padre is None:
            continue
        cache = next((h for h in ref if local(h).endswith("Cache")), None)
        if local(padre) == "tx":  # el nombre de una serie
            pt = cache.find(f"{{{c}}}pt") if cache is not None else None
            texto = pt.findtext(f"{{{c}}}v", "") if pt is not None else ""
            v = etree.Element(f"{{{c}}}v")
            v.text = texto
            padre.replace(ref, v)
            continue
        numerico = local(ref) == "numRef"
        fijo = etree.Element(f"{{{c}}}{'numLit' if numerico else 'strLit'}")
        if cache is not None and local(cache) == "multiLvlStrCache":
            nivel = cache.find(f"{{{c}}}lvl")
            puntos = list(nivel) if nivel is not None else []
            fijo.append(etree.Element(f"{{{c}}}ptCount", val=str(len(puntos))))
            fijo.extend(puntos)
        elif cache is not None:
            validos = ("formatCode", "ptCount", "pt") if numerico else ("ptCount", "pt")
            fijo.extend(h for h in list(cache) if local(h) in validos)
        else:
            fijo.append(etree.Element(f"{{{c}}}ptCount", val="0"))
        padre.replace(ref, fijo)
    for f in list(grafico.iter(f"{{{c}}}f")):
        ofimatica.quitar(f)


# --- Leer


class Numero:
    """Una celda numérica como trozo de texto: se lee como se ve y, si se sustituye, pasa a ser texto."""

    def __init__(self, celda, texto: str):
        self.celda, self.texto = celda, texto

    @property
    def text(self) -> str:
        return self.texto

    @text.setter
    def text(self, valor: str) -> None:
        if valor != self.texto:
            _texto_en_celda(self.celda, valor)
            self.texto = valor

    def get(self, _nombre):
        return None


def _formatos_de_fecha(paquete: Paquete) -> dict[int, bool]:
    """Por cada estilo de celda con formato de fecha, si muestra también la hora."""
    estilos = _destinos(paquete, paquete.principal(), ("styles",))
    if not estilos:
        return {}
    arbol = paquete.arbol(estilos[0])
    propios = {}
    for formato in arbol.iter(_x("numFmt")):
        codigo = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.|_.|\*.', "", formato.get("formatCode", ""))
        if re.search(r"[dy]", codigo, re.IGNORECASE):
            propios[formato.get("numFmtId")] = bool(re.search(r"h", codigo, re.IGNORECASE))
    salida = {}
    xfs = arbol.find(_x("cellXfs"))
    for i, xf in enumerate(xfs if xfs is not None else ()):
        identificador = xf.get("numFmtId", "0")
        if identificador in propios:
            salida[i] = propios[identificador]
        elif identificador.isdigit() and int(identificador) in FECHAS_INCORPORADAS:
            salida[i] = int(identificador) in HORAS_INCORPORADAS
    return salida


def _como_se_ve(texto: str, estilo: int, fechas: dict[int, bool], de_1904: bool) -> str:
    if estilo in fechas:
        try:
            serie = float(texto)
        except ValueError:
            return texto
        if 0 < serie < 2_958_466:
            if de_1904:
                base = datetime.datetime(1904, 1, 1)
            else:  # Excel cuenta el 29 de febrero de 1900, que no existió
                base = datetime.datetime(1899, 12, 30 if serie >= 61 else 31)
            fecha = base + datetime.timedelta(days=serie)
            con_hora = fechas[estilo] and serie % 1
            return fecha.strftime("%d/%m/%Y %H:%M" if con_hora else "%d/%m/%Y")
    return re.sub(r"^(-?\d+)\.0+$", r"\1", texto)


def _columna(referencia: str | None, posicion: int) -> str:
    m = re.match(r"[A-Z]+", referencia or "")
    return m.group(0) if m else f"#{posicion}"


def _valor(c, fechas, de_1904) -> list:
    """Los trozos de la celda: sus textos o la celda numérica."""
    tipo = c.get("t")
    if tipo == "inlineStr":
        return [t for t in c.iter(_x("t")) if t.text]
    if tipo in ("b", "e", "s", "str"):
        return []
    v = c.find(_x("v"))
    if v is None or not (v.text or "").strip():
        return []
    estilo = int(c.get("s", "0")) if c.get("s", "0").isdigit() else 0
    return [Numero(c, _como_se_ve(v.text.strip(), estilo, fechas, de_1904))]


def _celdas(texto: ofimatica.Texto, arbol, fechas, de_1904) -> None:
    cabeceras: dict[str, str] | None = None
    for fila in arbol.iter(_x("row")):
        valores = []
        for i, c in enumerate(fila.iter(_x("c"))):
            trozos = _valor(c, fechas, de_1904)
            if trozos:
                valores.append((_columna(c.get("r"), i), trozos))
        if not valores:
            continue
        for n, (columna, trozos) in enumerate(valores):
            if n:
                texto.anadir(" | ")
            if cabeceras and (cabecera := cabeceras.get(columna)):
                texto.anadir(f"{cabecera}: ")
            for t in trozos:
                texto.anadir(t.text, t)
        texto.anadir("\n")
        # La primera fila con texto es la de las cabeceras: da contexto a los valores de su columna.
        if cabeceras is None and any(isinstance(t, etree._Element) for _c, ts in valores for t in ts):
            cabeceras = {
                columna: " ".join("".join(t.text for t in trozos).split())[:MAXIMO_CABECERA]
                for columna, trozos in valores
            }


def _leer(paquete: Paquete) -> tuple[str, list[tuple]]:
    texto = ofimatica.Texto()
    fechas = _formatos_de_fecha(paquete)
    propiedades = paquete.arbol(paquete.principal()).find(_x("workbookPr"))
    de_1904 = propiedades is not None and propiedades.get("date1904") in ("1", "true")
    for n, (elemento, hoja) in enumerate(_hojas(paquete)):
        if n:
            texto.anadir("\n")
        texto.anadir("Hoja: ")
        texto.anadir(elemento.get("name", ""), elemento, "name")
        texto.anadir("\n")
        arbol = paquete.arbol(hoja)
        _celdas(texto, arbol, fechas, de_1904)
        for pie in arbol.iter(*(_x(n) for n in ("oddHeader", "oddFooter", "evenHeader", "evenFooter",
                                                 "firstHeader", "firstFooter"))):  # fmt: skip
            if pie.text:
                texto.anadir(pie.text, pie)
                texto.anadir("\n")
        for parte in _dibujos(paquete, hoja):
            texto.parte(paquete.arbol(parte), DIALECTO)
    return texto.resultado()


# --- Tras sustituir


def _celda_de(trozo):
    if isinstance(trozo, Numero):
        return trozo.celda
    return next((a for a in trozo.iterancestors() if a.tag == _x("c")), None)


def _texto_de(c) -> str:
    if c.get("t") == "inlineStr":
        return "".join(t.text or "" for t in c.iter(_x("t")))
    if c.get("t") in ("b", "e"):
        return ""
    return c.findtext(_x("v"), "")


def _unico(nombre: str, usados: set[str], maximo: int) -> str:
    candidato, n = nombre[:maximo], 2
    while candidato.lower() in usados:
        sufijo = f" ({n})"
        candidato, n = nombre[: maximo - len(sufijo)] + sufijo, n + 1
    usados.add(candidato.lower())
    return candidato


def _retocar(paquete: Paquete, cambiados: list) -> list[str]:
    avisos = []
    celdas = [c for c in map(_celda_de, cambiados) if c is not None]
    if any(c.get(MARCA) for c in celdas):
        avisos.append("formulas_sustituidas")
    # Nombres de hoja: sin los caracteres que Excel no admite, de 31 como máximo y distintos.
    usados: set[str] = set()
    for n, (elemento, hoja) in enumerate(_hojas(paquete)):
        nombre = elemento.get("name", "").translate(NO_PERMITIDOS_HOJA).strip().strip("'")
        elemento.set("name", _unico(nombre or f"Hoja{n + 1}", usados, 31))
        arbol = paquete.arbol(hoja)
        for c in arbol.iter(_x("c")):
            c.attrib.pop(MARCA, None)
        etree.cleanup_namespaces(arbol)
        for tabla in _destinos(paquete, hoja, ("table",)):
            _ajustar_columnas(paquete.arbol(tabla), arbol)
    return avisos


def _numero_de_columna(letras: str) -> int:
    n = 0
    for letra in letras:
        n = n * 26 + ord(letra) - 64
    return n


def _letras(n: int) -> str:
    letras = ""
    while n:
        n, resto = divmod(n - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _ajustar_columnas(tabla, hoja) -> None:
    """Excel exige que el nombre de cada columna de una tabla coincida con su cabecera, y que no se repita."""
    m = re.match(r"([A-Z]+)(\d+)", tabla.get("ref", ""))
    if not m or tabla.get("headerRowCount") == "0":
        return
    primera, fila = _numero_de_columna(m.group(1)), m.group(2)
    celdas = {}
    for c in hoja.iter(_x("c")):
        r = re.fullmatch(r"([A-Z]+)(\d+)", c.get("r", ""))
        if r and r.group(2) == fila:
            celdas[r.group(1)] = c
    usados: set[str] = set()
    for i, columna in enumerate(tabla.iter(_x("tableColumn"))):
        letras = _letras(primera + i)
        c = celdas.get(letras)
        actual = _texto_de(c) if c is not None else ""
        nombre = _unico(" ".join(actual.split()) or f"Columna{i + 1}", usados, 255)
        columna.set("name", nombre)
        if c is not None and nombre != actual:
            _texto_en_celda(c, nombre)


DIALECTO = ofimatica.Dialecto(
    nombre="Excel",
    tipos_principal=TIPOS_PRINCIPAL,
    conservadas=CONSERVADAS,
    contenido=_contenido,
    parrafo="a:p",
    textos=("a:t",),
    separadores={"a:br": "\n"},
    atributos=[
        ("xdr:cNvPr", "descr"),
        ("xdr:cNvPr", "title"),
        ("xdr:cNvPr", "name"),
        ("dgm:cNvPr", "descr"),
        ("dgm:cNvPr", "name"),
        ("a:hlinkClick", "tooltip"),
    ],
    contenedores=("xdr:pic", "xdr:graphicFrame"),
    prohibidos=[
        "x:f",
        "x:definedName",
        "x:externalReference",
        "x:pivotCache",
        "x:fileSharing",
        "x:rPh",
        "x:scenarios",
        "x:dataValidation",
        "x:hyperlink",
        "c:f",
        "c:externalData",
        "c:pivotSource",
    ],
    sueltos=[("c:v", "c:strLit"), ("c:v", "c:tx")],
    limpiar=_limpiar,
    leer_propio=_leer,
    retocar=_retocar,
)


def preparar(datos: bytes) -> tuple[dict, bytes]:
    return ofimatica.preparar(datos, DIALECTO)


def analizar(datos: bytes) -> dict:
    return ofimatica.analizar(datos, DIALECTO, preparar)


def leer(datos: bytes) -> dict:
    return ofimatica.leer(datos, DIALECTO)


imagen = ofimatica.imagen


def escribir(datos: bytes, *, tramos: list[list], imagenes: dict[str, str]) -> tuple[dict, bytes]:
    return ofimatica.escribir(datos, DIALECTO, tramos_=tramos, imagenes_=imagenes)


def textos(datos: bytes) -> dict:
    return ofimatica.textos(datos, DIALECTO)
