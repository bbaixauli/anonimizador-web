"""Eliminación de datos en un PDF.

El proceso tiene tres etapas:

1. `_preparar`: convierte formularios y anotaciones en contenido normal y quita las marcas que ocultan o
   sustituyen texto, para que todo lo que haya en la página se pueda encontrar.
2. `_tratar_pagina`: elimina el texto y los píxeles de los datos y escribe sus sustitutos.
3. `_reconstruir`: guarda un documento nuevo que solo conserva lo necesario para ver las páginas.
"""

import io
import math
from dataclasses import dataclass, field

import numpy as np
import pikepdf
import pymupdf
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageDraw

from .buscar import Unidad, buscar, buscar_aproximado, buscar_en_columnas, normalizar, ocr
from .inspector import abrir_entero, codigos, imagen

CATALOGO = {"/Type", "/Pages", "/Lang", "/OCProperties"}
PAGINA = {
    "/Type",
    "/Parent",
    "/MediaBox",
    "/CropBox",
    "/Rotate",
    "/UserUnit",
    "/Contents",
    "/Resources",
    "/Group",
}
# Claves que pueden contener texto o datos privados en cualquier objeto y no hacen falta para ver la página.
SOBRANTES = (
    "/Metadata", "/PieceInfo", "/LastModified", "/ActualText", "/Alt", "/Thumb", "/StructParent",
    "/StructParents", "/AA", "/OPI", "/Measure", "/PtData", "/Alternates", "/AF", "/Usage", "/CreatorInfo",
)  # fmt: skip
OCULTA = "Capa oculta"
CUERPO_MINIMO = 4


class ErrorLimpieza(Exception):
    """El PDF no se puede limpiar con garantías."""


@dataclass(frozen=True)
class Dato:
    valor: str
    sustituto: str = ""  # vacío: barra negra


@dataclass(frozen=True)
class Zona:
    """Parte de una página que se debe eliminar, en puntos y con el origen en la esquina superior izquierda."""

    pagina: int
    cuad: tuple


@dataclass
class Informe:
    textos: int = 0
    imagenes: int = 0
    codigos: int = 0
    avisos: list[str] = field(default_factory=list)


# --- 1. Preparación


def _capas_apagadas(datos: bytes) -> set[int]:
    """Capas que no se ven al abrir el documento. El indicador «on» de PyMuPDF no siempre lo refleja."""
    try:
        with pikepdf.open(io.BytesIO(datos)) as pdf:
            propiedades = pdf.Root.get("/OCProperties", Dictionary())
            config = propiedades.get("/D", Dictionary())
            apagadas = {o.objgen[0] for o in config.get("/OFF", Array())}
            if config.get("/BaseState") == Name.OFF:
                todas = {o.objgen[0] for o in propiedades.get("/OCGs", Array())}
                apagadas |= todas - {o.objgen[0] for o in config.get("/ON", Array())}
            return apagadas
    except (pikepdf.PdfError, pikepdf.PasswordError) as e:
        raise ErrorLimpieza("el PDF está dañado o protegido") from e


def _preparar(datos: bytes) -> bytes:
    apagadas = _capas_apagadas(datos)
    with pymupdf.open(stream=datos) as pdf:
        if not pdf.is_pdf or pdf.needs_pass or pdf.page_count == 0:
            raise ErrorLimpieza("no es un PDF legible, está protegido o no tiene páginas")
        capas = pdf.get_ocgs()
        # Los nombres de capa pueden contener datos; además, el nombre nuevo recuerda si estaba oculta.
        for n, xref in enumerate(capas, 1):
            nombre = f"{OCULTA if xref in apagadas else 'Capa'} {n}"
            pdf.xref_set_key(xref, "Name", pymupdf.get_pdf_str(nombre))
        pdf.bake(annots=True, widgets=True)
        # Las capas ocultas no se extraen ni se modifican: se activan mientras dura el tratamiento.
        if capas:
            pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", "null")
        datos = pdf.tobytes()
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        for pag in pdf.pages:
            # Caja y giro se heredan del nodo superior: se copian para poder cambiarlos por página.
            for clave in ("/MediaBox", "/CropBox", "/Rotate"):
                nodo = pag.obj
                while clave not in nodo and "/Parent" in nodo:
                    nodo = nodo.Parent
                if clave in nodo and nodo is not pag.obj:
                    pag.obj[clave] = nodo[clave]
            pag.contents_coalesce()
            _neutralizar(pdf, pag.obj, pag.obj.Contents)
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == Name.Form:
                _neutralizar(pdf, obj, obj)
        return _guardar(pdf)


def _neutralizar(pdf: pikepdf.Pdf, dueno, flujo) -> None:
    """Quita ActualText y otras propiedades del contenido y convierte las imágenes en línea en objetos."""
    salida, cambios = [], False
    for ins in pikepdf.parse_content_stream(flujo):
        operador = str(ins.operator)
        if operador in ("BDC", "DP") and ins.operands[0] != Name.OC:
            nuevo = "BMC" if operador == "BDC" else "MP"
            salida.append(pikepdf.ContentStreamInstruction([Name.Span], pikepdf.Operator(nuevo)))
            cambios = True
        elif operador in ("BMC", "MP"):
            salida.append(pikepdf.ContentStreamInstruction([Name.Span], ins.operator))
            cambios = True
        elif operador == "INLINE IMAGE":
            nombre = _objeto_imagen(pdf, dueno, ins.iimage)
            salida.append(pikepdf.ContentStreamInstruction([nombre], pikepdf.Operator("Do")))
            cambios = True
        else:
            salida.append(ins)
    if cambios:
        flujo.write(pikepdf.unparse_content_stream(salida))


def _objeto_imagen(pdf: pikepdf.Pdf, dueno, en_linea) -> Name:
    if en_linea.image_mask:
        obj = pikepdf.Stream(pdf, en_linea.read_bytes())
        obj.ImageMask, obj.BitsPerComponent = True, 1
        if en_linea.decode_parms is not None and "/Decode" in en_linea.obj:
            obj.Decode = en_linea.obj["/Decode"]
        obj.Width, obj.Height = en_linea.width, en_linea.height
    else:
        try:
            img = en_linea.as_pil_image().convert("RGB")
        except Exception as e:
            raise ErrorLimpieza("hay una imagen en línea que no se puede leer") from e
        obj = pikepdf.Stream(pdf, b"")
        _escribir_imagen(obj, img, False)
    obj.Type, obj.Subtype = Name.XObject, Name.Image
    if "/Resources" not in dueno:
        dueno.Resources = Dictionary()
    if "/XObject" not in dueno.Resources:
        dueno.Resources.XObject = Dictionary()
    nombre = Name(f"/EnLinea{len(dueno.Resources.XObject)}")
    dueno.Resources.XObject[nombre] = pdf.make_indirect(obj)
    return nombre


# --- 2. Datos de cada página


def _caracteres(pag: pymupdf.Page) -> list[tuple[Unidad, dict, dict]]:
    """Caracteres de la página con su línea y su tramo, incluidos los que quedan fuera de la parte visible."""
    banderas = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_MEDIABOX_CLIP & ~pymupdf.TEXT_PRESERVE_IMAGES
    salida, n = [], pag.number * 100_000
    for bloque in pag.get_text("rawdict", flags=banderas, clip=pymupdf.INFINITE_RECT())["blocks"]:
        for linea in bloque.get("lines", ()):
            n += 1
            for tramo in linea["spans"]:
                for c in tramo["chars"]:
                    q = pymupdf.recover_char_quad(linea["dir"], tramo, c)
                    cuad = tuple(tuple(p) for p in (q.ul, q.ur, q.lr, q.ll))
                    salida.append((Unidad(c["c"], cuad, n, pag.number), linea, tramo))
    return salida


def _envolver(cuads: list[tuple], direccion: tuple[float, float]) -> tuple:
    """Rectángulo mínimo, orientado según el texto, que contiene todos los cuadriláteros."""
    ux, uy = direccion
    p = np.array([pt for c in cuads for pt in c])
    ejes = np.array([[ux, uy], [-uy, ux]])
    a, b = (p @ ejes.T).min(0), (p @ ejes.T).max(0)
    esquinas = np.array([[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]])
    return tuple(map(tuple, (esquinas @ ejes).tolist()))


def _poligono(forma, cuad, color) -> None:
    forma.draw_polyline([pymupdf.Point(p) for p in (*cuad, cuad[0])])
    forma.finish(color=None, fill=color, width=0)


def _se_ve(original: pymupdf.Page, cuad) -> tuple[bool, tuple]:
    """Indica si hay tinta en la zona, tal como se ve la página original, y el color de fondo."""
    r = pymupdf.Quad(*(pymupdf.Point(cuad[i]) for i in (0, 1, 3, 2))).rect & original.rect
    if r.is_empty or r.width < 1 or r.height < 1:
        return False, (1, 1, 1)
    pix = original.get_pixmap(clip=r, dpi=144)
    px = np.frombuffer(pix.samples, np.uint8).reshape(-1, pix.n)[:, :3]
    colores, veces = np.unique(px // 16, axis=0, return_counts=True)
    fondo = px[(px // 16 == colores[veces.argmax()]).all(1)].mean(0)
    visible = bool((np.abs(px - fondo).max(1) > 60).mean() > 0.02)
    return visible, tuple(round(float(v) / 255, 3) for v in fondo)


@dataclass
class _Hueco:
    """Trozo de un dato en una sola línea."""

    cuad: tuple
    direccion: tuple[float, float]
    cuerpo: float
    visible: bool = False
    fondo: tuple = (1, 1, 1)
    texto: str = ""
    con_barra: bool = False

    @property
    def ancho(self) -> float:
        return math.dist(self.cuad[0], self.cuad[1])


def _localizar(pdf, original, buscados: list[Dato], inf: Informe) -> dict[int, list[_Hueco]]:
    """Busca los datos en el documento completo, porque pueden empezar en una página y acabar en otra."""
    caracteres = [c for pag in pdf for c in _caracteres(pag)]
    unidades = [c[0] for c in caracteres]
    por_unidad = {id(u): (linea, tramo) for u, linea, tramo in caracteres}
    huecos: dict[int, list[_Hueco]] = {}
    tratadas: set[int] = set()
    completas: dict[int, int] = {}  # longitud del valor más largo encontrado seguido en cada carácter
    for dato in sorted(buscados, key=lambda d: -len(normalizar(d.valor))):
        largo = len(normalizar(dato.valor))
        seguidos = buscar(unidades, dato.valor)
        for hallazgo in seguidos:
            for u in hallazgo:
                completas.setdefault(id(u), largo)
        for hallazgo in seguidos + buscar_en_columnas(unidades, dato.valor):
            ids = {id(u) for u in hallazgo}
            if not any(hallazgo is s for s in seguidos) and any(completas.get(i, 0) >= largo for i in ids):
                continue  # ese trozo ya pertenece a otra aparición completa
            if ids <= tratadas:
                continue  # forma parte de un valor más largo ya sustituido
            repetido = bool(ids & tratadas)
            tratadas |= ids
            inf.textos += 1
            lineas: dict[int, list[Unidad]] = {}
            for u in hallazgo:
                if u.texto.strip():
                    lineas.setdefault(u.linea, []).append(u)
            propios = []
            for us in lineas.values():
                linea, tramo = por_unidad[id(us[0])]
                h = _Hueco(_envolver([u.cuad for u in us], linea["dir"]), linea["dir"], tramo["size"])
                h.visible, h.fondo = _se_ve(original[us[0].pagina], h.cuad)
                h.con_barra = not dato.sustituto
                huecos.setdefault(us[0].pagina, []).append(h)
                propios.append(h)
            # El sustituto se escribe una vez, en el hueco más ancho de los que se ven.
            if dato.sustituto and not repetido and (vistos := [h for h in propios if h.visible]):
                max(vistos, key=lambda h: h.ancho).texto = dato.sustituto
    return huecos


def _tratar_pagina(pag, huecos: list[_Hueco], zonas: list[tuple], inf: Informe) -> list[tuple]:
    """Elimina el texto de la página y devuelve los polígonos que hay que borrar de sus imágenes."""
    antes = [c[0] for c in _caracteres(pag)]
    poligonos = [h.cuad for h in huecos] + zonas
    for cuad in poligonos:
        # Se estrecha para no tocar las letras vecinas: basta con cortar el centro de cada carácter.
        q = np.array(cuad)
        centro = [
            q[0] * 0.7 + q[3] * 0.3,
            q[1] * 0.7 + q[2] * 0.3,
            q[0] * 0.3 + q[3] * 0.7,
            q[1] * 0.3 + q[2] * 0.7,
        ]
        ancho = np.linalg.norm(q[1] - q[0]) or 1
        margen = (q[1] - q[0]) / ancho * min(0.6, ancho / 4)
        quad = pymupdf.Quad(*(pymupdf.Point(p) for p in
                              (centro[0] + margen, centro[1] - margen, centro[2] + margen, centro[3] - margen)))  # fmt: skip
        pag.add_redact_annot(quad, fill=False, cross_out=False)
    if poligonos:
        pag.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        _comprobar_posiciones(pag, antes)

    forma = pag.new_shape()
    for cuad in zonas:
        _poligono(forma, cuad, (0, 0, 0))
    visibles = [h for h in huecos if h.visible]
    for h in visibles:
        _poligono(forma, h.cuad, (0, 0, 0) if h.con_barra else h.fondo)
    forma.commit()
    for h in visibles:
        if h.texto:
            _escribir(pag, h, inf)
    return poligonos


def _comprobar_posiciones(pag, antes: list[Unidad]) -> None:
    """El texto que no se elimina debe seguir donde estaba."""
    posiciones: dict[str, list] = {}
    for u in antes:
        posiciones.setdefault(u.texto, []).append(u.cuad[3])
    for u, _, _ in _caracteres(pag):
        if u.texto.strip() and not any(math.dist(u.cuad[3], p) < 0.5 for p in posiciones.get(u.texto, ())):
            raise ErrorLimpieza(f"página {pag.number + 1}: el texto restante se ha desplazado")


def _escribir(pag, h: _Hueco, inf: Informe) -> None:
    """Escribe el sustituto dentro del hueco, reduciendo el cuerpo si hace falta."""
    cuerpo = min(h.cuerpo, h.ancho / pymupdf.get_text_length(h.texto, fontsize=1) * 0.99)
    if cuerpo < CUERPO_MINIMO:
        inf.avisos.append(f"página {pag.number + 1}: un sustituto queda demasiado pequeño para leerse")
    base = pymupdf.Point(h.cuad[3]) * 0.78 + pymupdf.Point(h.cuad[0]) * 0.22
    ux, uy = h.direccion
    tinta = (0, 0, 0) if sum(h.fondo) > 1.5 else (1, 1, 1)
    giro = pymupdf.Matrix(ux, -uy, uy, ux, 0, 0)
    pag.insert_text(base, h.texto, fontsize=cuerpo, color=tinta, morph=(base, giro))


# --- Imágenes


def _tratar_imagenes(
    pdf: pymupdf.Document, poligonos: dict[int, list[tuple]], datos: list[Dato], inf: Informe
):
    """Borra datos y códigos de los píxeles. Devuelve todas las imágenes decodificadas."""
    pintar: dict[int, list] = {}
    for pag in pdf:
        for info in pag.get_image_info(xrefs=True) if poligonos.get(pag.number) else ():
            if not info["xref"]:
                raise ErrorLimpieza(f"página {pag.number + 1}: hay una imagen que no se puede modificar")
            m = pymupdf.Matrix(info["transform"])
            if not m.a * m.d - m.b * m.c:
                continue
            for cuad in poligonos[pag.number]:
                q = [pymupdf.Point(p) * ~m for p in cuad]
                if (
                    max(p.x for p in q) > 0
                    and min(p.x for p in q) < 1
                    and max(p.y for p in q) > 0
                    and min(p.y for p in q) < 1
                ):
                    pintar.setdefault(info["xref"], []).append(
                        [(p.x * info["width"], p.y * info["height"]) for p in q]
                    )
    salida = {}
    for xref in range(1, pdf.xref_length()):
        if pdf.xref_get_key(xref, "Subtype")[1] != "/Image":
            continue
        mascara = pdf.xref_get_key(xref, "ImageMask")[1] == "true"
        img = imagen(pdf, xref)
        formas = list(pintar.get(xref, ()))
        if min(img.size) >= 12:
            palabras = ocr(img, 11)
            for d in datos:
                formas += [
                    [p for u in h for p in u.cuad]
                    for h in buscar(palabras, d.valor) + buscar_en_columnas(palabras, d.valor)
                ]
                # El OCR puede cambiar o perder una letra, que entonces quizá quede fuera de su caja.
                formas += [_ensanchar(h) for h in buscar_aproximado(palabras, d.valor)]
            for c in codigos(img):
                p = c.position
                formas.append([(q.x, q.y) for q in (p.top_left, p.top_right, p.bottom_right, p.bottom_left)])
                inf.codigos += 1
        if formas:
            inf.imagenes += 1
            lienzo = ImageDraw.Draw(img)
            negro = 0 if img.mode == "L" else (0, 0, 0)
            for f in formas:
                if len(f) == 4:
                    lienzo.polygon(f, fill=negro, outline=negro, width=2)
                else:
                    xs, ys = zip(*f, strict=True)
                    lienzo.rectangle((min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2), fill=negro)
        salida[xref] = (img, mascara)
    return salida


def _ensanchar(unidades: list[Unidad]) -> list[tuple]:
    """Puntos de las palabras con un margen lateral de una letra."""
    letra = max(abs(u.cuad[3][1] - u.cuad[0][1]) for u in unidades)
    return [(x + dx, y) for u in unidades for x, y in u.cuad for dx in (-letra, letra)]


def _escribir_imagen(obj, img: Image.Image, con_perdida: bool) -> None:
    obj.Width, obj.Height = img.size
    obj.ColorSpace = Name.DeviceGray if img.mode == "L" else Name.DeviceRGB
    obj.BitsPerComponent = 8
    for clave in ("/Decode", "/DecodeParms", "/Intent"):
        if clave in obj:
            del obj[clave]
    if isinstance(obj.get("/Mask"), Array):  # transparencia por color: ya no corresponde a los píxeles
        del obj["/Mask"]
    if con_perdida:
        b = io.BytesIO()
        img.save(b, "JPEG", quality=90)
        obj.write(b.getvalue(), filter=Name.DCTDecode)
    else:
        obj.write(img.tobytes())


def _escribir_mascara(obj, img: Image.Image) -> None:
    """Máscara de un bit: se conserva qué puntos pintan y se descarta la codificación original."""
    obj.Width, obj.Height, obj.BitsPerComponent = *img.size, 1
    for clave in ("/Decode", "/DecodeParms"):
        if clave in obj:
            del obj[clave]
    # MuPDF devuelve 255 donde la máscara pinta; en el PDF, por defecto, pinta el bit 0.
    obj.write(np.packbits(np.array(img) < 128, axis=1).tobytes())


# --- 3. Documento final


def _guardar(pdf: pikepdf.Pdf) -> bytes:
    b = io.BytesIO()
    pdf.save(b, deterministic_id=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    return b.getvalue()


def _recorrer(obj):
    """Diccionarios contenidos directamente en un objeto, incluido él mismo."""
    if isinstance(obj, (Dictionary, pikepdf.Stream)):
        yield obj
        hijos = [v for _, v in obj.items()]
    elif isinstance(obj, Array):
        hijos = list(obj)
    else:
        return
    for h in hijos:
        if isinstance(h, pikepdf.Object) and not h.is_indirect:
            yield from _recorrer(h)


def _reconstruir(datos: bytes, imagenes: dict, cajas: list[dict]) -> bytes:
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        for xref, (img, mascara) in imagenes.items():
            obj = pdf.get_object(xref, 0)
            if mascara:
                _escribir_mascara(obj, img)
            else:
                _escribir_imagen(obj, img, obj.get("/Filter") in (Name.DCTDecode, Name.JPXDecode))
        for pag, caja in zip(pdf.pages, cajas, strict=True):
            for clave in [k for k in pag.obj if k not in PAGINA]:
                del pag.obj[clave]
            for clave, valor in caja.items():
                if valor is None:
                    if clave in pag.obj:
                        del pag.obj[clave]
                else:
                    pag.obj[clave] = valor
        for clave in [k for k in pdf.Root if k not in CATALOGO]:
            del pdf.Root[clave]
        for clave in [k for k in pdf.trailer if k not in ("/Root", "/Size")]:
            del pdf.trailer[clave]
        for obj in pdf.objects:
            for d in _recorrer(obj):
                for clave in SOBRANTES:
                    if clave in d:
                        del d[clave]
        capas = [o for o in pdf.objects if isinstance(o, Dictionary) and o.get("/Type") == Name.OCG]
        if capas:
            ocultas = [o for o in capas if str(o.get("/Name", "")).startswith(OCULTA)]
            pdf.Root.OCProperties = Dictionary(OCGs=Array(capas), D=Dictionary(OFF=Array(ocultas)))
        limpio = _guardar(pdf)
    # Segunda lectura: los objetos que han quedado sin referencias ya no se copian.
    with pikepdf.open(io.BytesIO(limpio)) as pdf:
        pdf.remove_unreferenced_resources()
        return _guardar(pdf)


def limpiar(datos: bytes, buscados: list[Dato], zonas: list[Zona] = ()) -> tuple[bytes, Informe]:
    """Elimina los valores y las zonas indicadas y devuelve un PDF nuevo."""
    inf = Informe()
    preparado = _preparar(datos)
    with pymupdf.open(stream=datos) as original, pymupdf.open(stream=preparado) as pdf:
        cajas, poligonos = [], {}
        with pikepdf.open(io.BytesIO(preparado)) as p:
            for pag in p.pages:
                cajas.append({
                    c: ([float(v) for v in pag.obj[c]] if c != "/Rotate" else int(pag.obj[c])) if c in pag.obj else None
                    for c in ("/MediaBox", "/CropBox", "/Rotate")
                })  # fmt: skip
        propias: dict[int, list[tuple]] = {}
        for z in zonas:
            pag, caja = original[z.pagina], cajas[z.pagina]
            hoja = caja["/MediaBox"]
            recorte = caja["/CropBox"] or hoja
            # La esquina visible es la intersección de ambas cajas, en coordenadas PDF.
            origen = pymupdf.Point(max(recorte[0], hoja[0]) - hoja[0], hoja[3] - min(recorte[3], hoja[3]))
            propias.setdefault(z.pagina, []).append(
                tuple(tuple(pymupdf.Point(q) * pag.derotation_matrix + origen) for q in z.cuad)
            )
        # Sin recorte ni giro, todo el contenido es alcanzable y ambos documentos comparten coordenadas.
        pdf, original = abrir_entero(pdf), abrir_entero(original)
        huecos = _localizar(pdf, original, buscados, inf)
        for pag in pdf:
            poligonos[pag.number] = _tratar_pagina(
                pag, huecos.get(pag.number, []), propias.get(pag.number, []), inf
            )
        datos_medios = pdf.tobytes()
    with pymupdf.open(stream=datos_medios) as pdf:
        imagenes = _tratar_imagenes(pdf, poligonos, buscados, inf)
    return _reconstruir(datos_medios, imagenes, cajas), inf


def modo_seguro(limpio: bytes, ppp: int = 200) -> bytes:
    """Convierte las páginas ya limpias en imágenes y crea un PDF nuevo solo con ellas."""
    with pymupdf.open(stream=limpio) as pdf, pikepdf.new() as nuevo:
        for pag in pdf:
            pix = pag.get_pixmap(dpi=ppp)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            ancho, alto = pag.rect.width, pag.rect.height
            obj = pikepdf.Stream(nuevo, b"")
            _escribir_imagen(obj, img, True)
            obj.Type, obj.Subtype = Name.XObject, Name.Image
            hoja = nuevo.add_blank_page(page_size=(ancho, alto))
            hoja.obj.Resources = Dictionary(XObject=Dictionary(P=nuevo.make_indirect(obj)))
            hoja.obj.Contents = nuevo.make_stream(f"q {ancho} 0 0 {alto} 0 0 cm /P Do Q".encode())
        return _guardar(nuevo)
