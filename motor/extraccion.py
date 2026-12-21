"""Texto analizable de un PDF y posición de cada carácter en su página.

`extraer` se ejecuta en un proceso aparte (ver `motor.aislado`) y devuelve un diccionario que se puede
pasar a JSON; `Extraido` lo interpreta. Las coordenadas son las de la página sin girar, en puntos, que
son las que usa PyMuPDF para tachar: así una página girada se trata igual que las demás.
"""

import logging
import unicodedata
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Origen de cada carácter
VISIBLE, OCULTO, FORMULARIO, ANOTACION, RECONOCIDO = "t", "o", "f", "a", "r"

# Una imagen menor que esta parte de la página no se considera contenido que leer (iconos, adornos).
IMAGEN_MINIMA = 0.02
# Una página con imágenes que cubren al menos esta parte y casi sin texto visible está escaneada.
ESCANEADA = 0.5
TEXTO_MINIMO = 20
# Con más caracteres ilegibles que esta proporción, el texto no sirve y hay que leer la página.
ILEGIBLE = 0.1
# Muchos trazos y ningún texto: probablemente texto convertido en dibujo.
TRAZOS = 200
FIN_DE_FRASE = ".!?:;"


@dataclass
class _Bloque:
    caja: tuple[float, float, float, float]
    lineas: list[list[tuple[str, tuple[float, float, float, float], str]]]  # carácter, caja, origen
    celdas: list["_Bloque"] | None = None  # si es una tabla, sus celdas por filas


def _ilegible(c: str) -> bool:
    return c == "�" or unicodedata.category(c) in ("Co", "Cc", "Cs")


def _area(r) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _interseccion(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _dentro(caja, visible) -> bool:
    return _interseccion(caja, visible) >= 0.5 * max(_area(caja), 1e-6)


# --- Orden de lectura


def _orden(bloques: list[_Bloque]) -> list[_Bloque]:
    """Corte XY recursivo: separa por el hueco más ancho, horizontal o vertical, y repite en cada parte.

    Ordena las columnas de izquierda a derecha y las filas de una tabla de arriba abajo.
    """
    if len(bloques) <= 1:
        return bloques
    mejor = None
    for eje in (1, 0):  # primero filas, después columnas
        tramos = sorted((b.caja[eje], b.caja[eje + 2]) for b in bloques)
        fin = tramos[0][1]
        for inicio, final in tramos[1:]:
            if inicio > fin:
                hueco = inicio - fin
                # Un hueco vertical tiene que ser claro para separar columnas, no palabras sueltas.
                if (eje == 1 or hueco >= 5) and (mejor is None or hueco > mejor[0]):
                    mejor = (hueco, eje, (fin + inicio) / 2)
            fin = max(fin, final)
    if mejor is None:
        # Sin huecos: se solapan en las dos direcciones. Si están en la misma línea, de izquierda a derecha.
        primero = min(bloques, key=lambda b: b.caja[1])
        if all(b.caja[1] < primero.caja[3] for b in bloques):
            return sorted(bloques, key=lambda b: b.caja[0])
        return sorted(bloques, key=lambda b: (b.caja[1], b.caja[0]))
    _hueco, eje, corte = mejor
    antes = [b for b in bloques if b.caja[eje + 2] <= corte]
    despues = [b for b in bloques if b.caja[eje + 2] > corte]
    return _orden(antes) + _orden(despues)


# --- Lectura de cada página


def _trozos(caracteres: list, horizontal: bool, cortes: set[int]) -> list[list]:
    """Parte una línea por los huecos grandes: MuPDF une lo que está a la misma altura, como dos columnas.

    `cortes`: posiciones donde empieza otro trozo de texto del PDF, como otra celda. Ahí basta un hueco
    algo mayor que un espacio; en el resto, tiene que ser de más de una letra de alto.
    """
    if not horizontal:
        return [caracteres]
    alto = max((k[3] - k[1] for _c, k, _o in caracteres), default=0)
    trozos, actual, fin, cambio = [], [], None, False
    for i, (c, caja, origen) in enumerate(caracteres):
        cambio = cambio or i in cortes
        if not c.isspace():
            hueco = caja[0] - fin if fin is not None else 0
            if fin is not None and (hueco > max(alto, 6) or (cambio and hueco > 0.45 * alto)):
                while actual and actual[-1][0].isspace():
                    actual.pop()
                trozos.append(actual)
                actual = []
            fin, cambio = caja[2], False
        if actual or not c.isspace():
            actual.append((c, caja, origen))
    if actual:
        trozos.append(actual)
    return trozos


def _caja(caracteres) -> tuple[float, float, float, float]:
    cajas = [k for c, k, _o in caracteres if not c.isspace()] or [k for _c, k, _o in caracteres]
    return (
        min(k[0] for k in cajas),
        min(k[1] for k in cajas),
        max(k[2] for k in cajas),
        max(k[3] for k in cajas),
    )


def _bloques_de_texto(pagina, visible, tapados) -> tuple[list[_Bloque], int, int]:
    """Trozos de línea, el número de caracteres visibles y el de ilegibles."""
    import pymupdf

    # Sin recortar a la página (el texto de fuera también está en el fichero) y separando las ligaduras.
    opciones = pymupdf.TEXT_PRESERVE_WHITESPACE
    datos = pagina.get_text("rawdict", flags=opciones, clip=pymupdf.INFINITE_RECT())
    bloques, visibles, ilegibles = [], 0, 0
    for b in datos["blocks"]:
        if b["type"] != 0:
            continue
        for linea in b["lines"]:
            caracteres, cortes = [], set()
            for span in linea["spans"]:
                cortes.add(len(caracteres))
                invisible = span.get("alpha", 255) == 0
                for ch in span["chars"]:
                    caja = tuple(round(x, 2) for x in ch["bbox"])
                    oculto = invisible or not _dentro(caja, visible) or any(_dentro(caja, t) for t in tapados)
                    if not oculto and not ch["c"].isspace():
                        visibles += 1
                        ilegibles += _ilegible(ch["c"])
                    caracteres.append((ch["c"], caja, OCULTO if oculto else VISIBLE))
            horizontal = abs(linea["dir"][1]) < 0.01 and linea["dir"][0] > 0
            bloques += [_Bloque(_caja(t), [t]) for t in _trozos(caracteres, horizontal, cortes) if t]
    return bloques, visibles, ilegibles


def _centro(caja) -> tuple[float, float]:
    return (caja[0] + caja[2]) / 2, (caja[1] + caja[3]) / 2


def _en(punto, caja) -> bool:
    return caja[0] <= punto[0] <= caja[2] and caja[1] <= punto[1] <= caja[3]


def _tablas(pagina, bloques: list[_Bloque]) -> list[_Bloque]:
    """Sustituye los trozos que caen en una tabla con líneas por un bloque que se lee fila a fila."""
    try:
        tablas = pagina.find_tables().tables
    except Exception:
        log.warning("no se pueden buscar las tablas de la página", exc_info=True)
        return bloques  # sin tablas, el corte XY las lee por columnas
    for tabla in tablas:
        if tabla.row_count < 2 or tabla.col_count < 2:
            continue
        dentro = [b for b in bloques if _en(_centro(b.caja), tabla.bbox)]
        if not dentro:
            continue
        celdas = []
        for fila in tabla.rows:
            for celda in fila.cells:
                if celda is None:
                    continue
                suyos = sorted(
                    (b for b in dentro if _en(_centro(b.caja), celda)), key=lambda b: (b.caja[1], b.caja[0])
                )
                if suyos:
                    celdas.append(_Bloque(_caja([c for b in suyos for linea in b.lineas for c in linea]),
                                          [linea for b in suyos for linea in b.lineas]))  # fmt: skip
        usados = {id(b) for b in dentro if any(_en(_centro(b.caja), c) for c in _cajas(tabla))}
        bloques = [b for b in bloques if id(b) not in usados]
        bloques.append(_Bloque(tuple(tabla.bbox), [], celdas))
    return bloques


def _cajas(tabla) -> list:
    return [c for fila in tabla.rows for c in fila.cells if c is not None]


def _parrafos(bloques: list[_Bloque]) -> list[_Bloque]:
    """Une los trozos ya ordenados que forman un párrafo: uno justo debajo del otro y solapados en horizontal."""
    parrafos: list[_Bloque] = []
    for b in bloques:
        if b.celdas is not None:
            parrafos += b.celdas
            parrafos.append(_Bloque(b.caja, []))  # separa lo que siga de la última celda
            continue
        if parrafos and parrafos[-1].lineas:
            p = parrafos[-1]
            ultima = _caja(p.lineas[-1])
            alto = ultima[3] - ultima[1]
            debajo = 0 <= b.caja[1] - ultima[1] and b.caja[1] - ultima[3] < 0.8 * alto
            if debajo and b.caja[0] < ultima[2] and ultima[0] < b.caja[2]:
                p.lineas.extend(b.lineas)
                continue
        parrafos.append(_Bloque(b.caja, list(b.lineas)))
    return parrafos


def _tapados(pagina) -> tuple[list[tuple], list[tuple], int]:
    """Imágenes de la página, zonas de texto que una imagen posterior tapa y número de trazos."""
    imagenes, textos, tapados, trazos = [], [], [], 0
    for tipo, caja in pagina.get_bboxlog():
        if tipo.endswith("-path"):
            trazos += 1
        elif tipo.endswith("-text"):
            textos.append(tuple(caja))
        elif tipo in ("fill-image", "fill-imgmask"):
            imagenes.append(tuple(caja))
            tapados += [t for t in textos if _dentro(t, caja)]
    return imagenes, tapados, trazos


def _extras(pagina) -> list[_Bloque]:
    """Valores de formulario y textos de las anotaciones, situados en su rectángulo."""
    bloques = []

    def anadir(texto, caja, origen):
        texto = " ".join(str(texto or "").split())
        if texto:
            caja = tuple(round(x, 2) for x in caja)
            bloques.append(_Bloque(caja, [[(c, caja, origen) for c in texto]]))

    for w in pagina.widgets() or ():
        valor = w.field_value
        if isinstance(valor, list | tuple):
            valor = " ".join(map(str, valor))
        if w.field_type_string in ("CheckBox", "RadioButton", "Button", "Signature"):
            continue
        anadir(valor, w.rect, FORMULARIO)
    for a in pagina.annots() or ():
        info = a.info
        for clave in ("title", "subject", "content"):
            anadir(info.get(clave), a.rect, ANOTACION)
    return bloques


def _pagina(pagina) -> tuple[list[_Bloque], dict]:
    # Las coordenadas de PyMuPDF empiezan en la esquina del recorte, no en la de la hoja.
    visible = (0.0, 0.0, pagina.cropbox.width, pagina.cropbox.height)
    area = max(_area(visible), 1.0)
    imagenes, tapados, trazos = _tapados(pagina)
    bloques, visibles, ilegibles = _bloques_de_texto(pagina, visible, tapados)
    if trazos >= 4 and visibles:
        bloques = _tablas(pagina, bloques)
    relevantes = [i for i in imagenes if _interseccion(i, visible) >= IMAGEN_MINIMA * area]
    cubierto = min(1.0, sum(_interseccion(i, visible) for i in relevantes) / area)
    motivos = []
    if any(o == OCULTO for b in bloques for linea in b.lineas for _c, _k, o in linea):
        motivos.append("texto_oculto")
    if visibles and ilegibles / visibles > ILEGIBLE:
        motivos.append("ilegible")
    if not visibles and not relevantes and trazos >= TRAZOS:
        motivos.append("trazos")
    legibles = visibles - ilegibles if "ilegible" not in motivos else 0
    if cubierto >= ESCANEADA and legibles < TEXTO_MINIMO:
        tipo = "escaneada"
    elif relevantes and legibles:
        tipo = "mixta"
    elif legibles:
        tipo = "textual"
    elif relevantes or "trazos" in motivos or visibles:
        tipo = "escaneada"
    else:
        tipo = "vacia"
    # Zonas que hay que leer con OCR: la página entera si su texto no sirve, o solo las imágenes.
    if tipo == "escaneada" or "ilegible" in motivos:
        ocr = [visible]
    else:
        ocr = relevantes
    datos = {
        "ancho": round(pagina.rect.width, 2),
        "alto": round(pagina.rect.height, 2),
        "rotacion": pagina.rotation,
        "visible": [round(x, 2) for x in visible],
        "tipo": tipo,
        "motivos": motivos,
        "ocr": [[round(x, 2) for x in r] for r in ocr],
    }
    return _parrafos(_orden(bloques)) + _extras(pagina), datos


# --- Texto


def _guion(linea, siguiente) -> bool:
    """La línea acaba con un guion que parte una palabra que sigue en la siguiente."""
    texto = "".join(c for c, _k, _o in linea).rstrip()
    primero = next((c for c, _k, _o in siguiente if not c.isspace()), "")
    return len(texto) >= 2 and texto[-1] in "-­‐" and texto[-2].isalpha() and primero.islower()


def extraer(datos: bytes) -> dict:
    """Texto del documento y, por cada carácter, su posición o None si es un separador añadido.

    Cada posición es `[página, x0, y0, x1, y1, origen, línea]`. Los saltos de línea se conservan, porque
    las reglas los tratan como espacios; entre bloques hay una línea en blanco, y entre páginas también,
    salvo si la frase sigue en la siguiente.
    """
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    texto: list[str] = []
    posiciones: list = []
    paginas = []
    numero_linea = 0

    def separar(s: str) -> None:
        texto.extend(s)
        posiciones.extend([None] * len(s))

    with pymupdf.open(stream=datos, filetype="pdf") as doc:
        for n, pagina in enumerate(doc):
            bloques, info = _pagina(pagina)
            paginas.append(info)
            if texto and bloques:
                anterior = "".join(texto).rstrip()
                separar("\n" if anterior and anterior[-1] not in FIN_DE_FRASE else "\n\n")
            bloques = [b for b in bloques if b.lineas]
            for i, bloque in enumerate(bloques):
                if i:
                    separar("\n\n")
                lineas = bloque.lineas
                for j, linea in enumerate(lineas):
                    numero_linea += 1
                    partida = j + 1 < len(lineas) and _guion(linea, lineas[j + 1])
                    caracteres = list(linea)
                    while caracteres and caracteres[-1][0].isspace():
                        caracteres.pop()
                    if partida:
                        # El guion no va al texto, pero su caja se suma a la letra anterior para tacharlo.
                        guion = caracteres.pop()
                        c, caja, origen = caracteres.pop()
                        caja = (min(caja[0], guion[1][0]), min(caja[1], guion[1][1]),
                                max(caja[2], guion[1][2]), max(caja[3], guion[1][3]))  # fmt: skip
                        caracteres.append((c, caja, origen))
                    for c, caja, origen in caracteres:
                        texto.append(c)
                        posiciones.append([n, *caja, origen, numero_linea])
                    if j + 1 < len(lineas) and not partida:
                        separar("\n")
    return {"texto": "".join(texto), "posiciones": posiciones, "paginas": paginas}


@dataclass(frozen=True)
class Zona:
    pagina: int
    caja: tuple[float, float, float, float]
    origen: str


class Extraido:
    def __init__(self, datos: dict):
        self.texto: str = datos["texto"]
        self.posiciones: list = datos["posiciones"]
        self.paginas: list[dict] = datos["paginas"]

    def zonas(self, inicio: int, fin: int) -> list[Zona]:
        """Rectángulos que ocupan los caracteres del tramo: uno por cada línea por la que pasa."""
        zonas: list[Zona] = []
        grupo, caja = None, None
        for p in self.posiciones[inicio:fin]:
            if p is None:
                continue
            pagina, x0, y0, x1, y1, origen, linea = p
            if grupo == (pagina, origen, linea):
                caja = (min(caja[0], x0), min(caja[1], y0), max(caja[2], x1), max(caja[3], y1))
                continue
            if grupo:
                zonas.append(Zona(grupo[0], caja, grupo[1]))
            grupo, caja = (pagina, origen, linea), (x0, y0, x1, y1)
        if grupo:
            zonas.append(Zona(grupo[0], caja, grupo[1]))
        return zonas

    def necesita_ocr(self) -> list[int]:
        return [i for i, p in enumerate(self.paginas) if p["ocr"]]

    def anadir_ocr(self, lectura: dict) -> None:
        """Añade al final del texto lo leído con `motor.ocr.reconocer` en una página.

        Cada carácter ocupa la caja de su palabra: así se tacha la palabra entera.
        """
        n = lectura["pagina"]
        self.paginas[n]["confianza_ocr"] = lectura["confianza"]
        self.anadir(n, [(w[0], tuple(w[1:5]), w[6]) for w in lectura["palabras"]])

    def anadir(self, pagina: int, palabras: list[tuple[str, tuple, int]]) -> None:
        """Añade al final del texto palabras leídas en una página, con su caja y su número de línea."""
        if not palabras:
            return
        base = max((p[6] for p in self.posiciones if p), default=0)
        texto, posiciones = list(self.texto), self.posiciones
        if texto:
            texto += "\n\n"
            posiciones += [None, None]
        anterior = None
        for palabra, caja, linea in palabras:
            if anterior is not None:
                texto.append(" " if linea == anterior else "\n")
                posiciones.append(None)
            texto += palabra
            posiciones += [[pagina, *caja, RECONOCIDO, base + linea]] * len(palabra)
            anterior = linea
        self.texto = "".join(texto)

    def dudosas(self, minima: float) -> list[int]:
        """Páginas leídas con OCR con una confianza media menor que `minima`."""
        return [
            i
            for i, p in enumerate(self.paginas)
            if p.get("confianza_ocr") is not None and p["confianza_ocr"] < minima
        ]


def tachaduras(extraido: Extraido, hallazgos, sustitutos: list[str]) -> list[dict]:
    """Lo que hay que tachar en el PDF (ver `motor.redaccion.tachar`) por cada hallazgo y su sustituto.

    Una máscara de barras se dibuja como barra. Un hallazgo que no se puede situar es un error: no se
    puede entregar un documento sin saber si el dato sigue en él.
    """
    salida = []
    for h, s in zip(hallazgos, sustitutos, strict=True):
        zonas = extraido.zonas(h.inicio, h.fin)
        if not zonas:
            raise ValueError("hay un dato que no se puede situar en el documento")
        salida.append(
            {
                "zonas": [[z.pagina, *z.caja, z.origen] for z in zonas],
                "sustituto": "" if set(s) <= {"█"} else s,
            }
        )
    return salida
