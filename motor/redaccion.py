"""Tachado de los datos en el PDF.

1. `preparar`: convierte formularios y anotaciones en contenido normal, quita las marcas que ocultan o
   sustituyen texto (`ActualText`), convierte las imágenes en línea en objetos y activa las capas
   ocultas. Se extrae el texto del documento ya preparado, para que todo lo que contiene sea localizable.
2. `tachar`: elimina el texto y los píxeles de cada zona y escribe los sustitutos.

Las dos funciones se ejecutan en el proceso aislado (ver `motor.aislado`). La limpieza de los elementos
que no se ven (metadatos, adjuntos, firmas...) es una etapa posterior.
"""

import io
import math

import numpy as np
import pikepdf
import pymupdf
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageDraw

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

OCULTA = "Capa oculta"
CUERPO_MINIMO = 4
# Origen de la zona (ver `motor.extraccion`): texto del PDF o leído de una imagen.
TEXTO, RECONOCIDO = set("tofa"), "r"
ZONA = "z"  # dibujada a mano al revisar: se elimina todo lo que hay debajo


class ErrorRedaccion(Exception):
    """El PDF no se puede tratar con garantías. El mensaje no contiene datos del documento."""


# --- 1. Preparación


def _capas_apagadas(datos: bytes) -> set[int]:
    """Capas que no se ven al abrir el documento. El indicador «on» de PyMuPDF no siempre lo refleja."""
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        propiedades = pdf.Root.get("/OCProperties", Dictionary())
        config = propiedades.get("/D", Dictionary())
        apagadas = {o.objgen[0] for o in config.get("/OFF", Array())}
        if config.get("/BaseState") == Name.OFF:
            todas = {o.objgen[0] for o in propiedades.get("/OCGs", Array())}
            apagadas |= todas - {o.objgen[0] for o in config.get("/ON", Array())}
        return apagadas


def _guardar(pdf: pikepdf.Pdf) -> bytes:
    salida = io.BytesIO()
    pdf.save(salida, deterministic_id=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    return salida.getvalue()


def _escribir_imagen(obj, img: Image.Image, con_perdida: bool) -> None:
    """Codifica de nuevo la imagen: se descartan los metadatos que lleve dentro."""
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


def _objeto_imagen(pdf: pikepdf.Pdf, dueno, en_linea) -> Name:
    if en_linea.image_mask:
        obj = pikepdf.Stream(pdf, en_linea.read_bytes())
        obj.ImageMask, obj.BitsPerComponent = True, 1
        if "/Decode" in en_linea.obj:
            obj.Decode = en_linea.obj["/Decode"]
        obj.Width, obj.Height = en_linea.width, en_linea.height
    else:
        try:
            img = en_linea.as_pil_image().convert("RGB")
        except Exception as e:
            raise ErrorRedaccion("hay una imagen en línea que no se puede leer") from e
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


def _firmado(datos: bytes) -> bool:
    """El documento lleva una firma digital, que el resultado ya no conservará."""
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        formulario = pdf.Root.get("/AcroForm", Dictionary())
        if int(formulario.get("/SigFlags", 0)) & 1:
            return True
        return any(c.get("/FT") == Name.Sig and "/V" in c for c in formulario.get("/Fields", Array()))


OCULTO, NO_SE_VE = 2, 32  # indicadores de una anotación que no se muestra


def _campos_de_firma(pdf: pymupdf.Document) -> list[list[float]]:
    """Los recuadros visibles de los campos de firma, `[página, x0, y0, x1, y1]` en la página sin girar.

    Al preparar, su aspecto pasa a ser contenido de la página y ya no se distinguen: se leen antes.
    """
    salida = []
    for pag in pdf:
        ancho, alto = pag.rect.width, pag.rect.height
        pagina = pymupdf.Rect(0, 0, alto, ancho) if pag.rotation % 180 else pymupdf.Rect(0, 0, ancho, alto)
        for w in pag.widgets(types=[pymupdf.PDF_WIDGET_TYPE_SIGNATURE]):
            tipo, valor = pdf.xref_get_key(w.xref, "F")
            indicadores = int(valor) if tipo == "int" else 0
            r = w.rect & pagina
            if indicadores & (OCULTO | NO_SE_VE) or r.is_empty or r.width < 1 or r.height < 1:
                continue
            salida.append([pag.number, *(round(v, 2) for v in r)])
    return salida


def preparar(datos: bytes) -> tuple[dict, bytes]:
    """Devuelve el número de capas ocultas que se han activado, si estaba firmado, los recuadros de firma
    (`_campos_de_firma`) y el documento preparado."""
    try:
        apagadas = _capas_apagadas(datos)
        firmado = _firmado(datos)
    except (pikepdf.PdfError, pikepdf.PasswordError) as e:
        raise ErrorRedaccion("el PDF está dañado o protegido") from e
    with pymupdf.open(stream=datos, filetype="pdf") as pdf:
        if pdf.needs_pass or pdf.page_count == 0:
            raise ErrorRedaccion("el PDF está protegido o no tiene páginas")
        capas = pdf.get_ocgs()
        firmas = _campos_de_firma(pdf)
        # Los nombres de capa pueden contener datos; además, el nombre nuevo recuerda si estaba oculta.
        for n, xref in enumerate(capas, 1):
            nombre = f"{OCULTA if xref in apagadas else 'Capa'} {n}"
            pdf.xref_set_key(xref, "Name", pymupdf.get_pdf_str(nombre))
        pdf.bake(annots=True, widgets=True)
        # Las capas ocultas no se extraen ni se modifican: se activan durante el tratamiento.
        if capas:
            pdf.xref_set_key(pdf.pdf_catalog(), "OCProperties", "null")
        datos = pdf.tobytes()
    with pikepdf.open(io.BytesIO(datos)) as pdf:
        for pag in pdf.pages:
            # Caja y giro se heredan del nodo superior: se copian para poder tratar cada página aparte.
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
        ocultas = sum(1 for x in capas if x in apagadas)
        return {"capas_ocultas": ocultas, "firmado": firmado, "firmas": firmas}, _guardar(pdf)


# --- 2. Tachado


def _caracteres(pag: pymupdf.Page) -> list[tuple[str, tuple[float, float, float, float], float]]:
    """Carácter, caja y cuerpo de letra."""
    banderas = pymupdf.TEXT_PRESERVE_WHITESPACE
    salida = []
    for bloque in pag.get_text("rawdict", flags=banderas, clip=pymupdf.INFINITE_RECT())["blocks"]:
        for linea in bloque.get("lines", ()):
            for tramo in linea["spans"]:
                salida += [(c["c"], tuple(c["bbox"]), tramo["size"]) for c in tramo["chars"]]
    return salida


def _cuerpo(caracteres: list, caja) -> float | None:
    """Cuerpo de letra del texto que había en la zona."""
    tamanos = [
        t
        for _c, k, t in caracteres
        if caja[0] <= (k[0] + k[2]) / 2 <= caja[2] and caja[1] <= (k[1] + k[3]) / 2 <= caja[3]
    ]
    return max(tamanos) if tamanos else None


def _comprobar_posiciones(pag: pymupdf.Page, antes: list) -> None:
    """El texto que no se elimina debe seguir donde estaba."""
    posiciones: dict[str, list] = {}
    for c, caja, _t in antes:
        posiciones.setdefault(c, []).append(caja[:2])
    for c, caja, _t in _caracteres(pag):
        if c.strip() and not any(math.dist(caja[:2], p) < 0.5 for p in posiciones.get(c, ())):
            raise ErrorRedaccion(f"página {pag.number + 1}: el texto restante se ha desplazado")


def _toca(zona, caja) -> bool:
    return pymupdf.Rect(zona).intersects(pymupdf.Rect(caja))


def _eliminar_zonas(pag: pymupdf.Page, zonas: list) -> None:
    """Elimina el texto y los trazos que tocan cada zona, y comprueba que no queda nada.

    Un trazo que pasa por la zona, como el borde de una tabla, se elimina entero: no se puede recortar.
    Las imágenes se pintan aparte, en sus píxeles (`_imagenes`).
    """
    for caja in zonas:
        pag.add_redact_annot(pymupdf.Rect(caja), fill=False, cross_out=False)
    pag.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
    )
    for caja in zonas:
        r = pymupdf.Rect(caja)
        if any(_toca(r, c) for _l, c, _t in _caracteres(pag) if _l.strip()):
            raise ErrorRedaccion(f"página {pag.number + 1}: queda texto en una zona dibujada")
        if any(r.intersects(d["rect"]) for d in pag.get_drawings()):
            raise ErrorRedaccion(f"página {pag.number + 1}: quedan trazos en una zona dibujada")


def _estrechar(caja) -> pymupdf.Rect:
    """Solo el centro de los caracteres: basta para eliminarlos y no se tocan los vecinos."""
    x0, y0, x1, y1 = caja
    alto, ancho = y1 - y0, x1 - x0
    margen = min(0.6, ancho / 4)
    return pymupdf.Rect(x0 + margen, y0 + 0.3 * alto, x1 - margen, y1 - 0.3 * alto)


def _fondo(pag: pymupdf.Page, caja) -> tuple[float, float, float]:
    """Color de fondo de la zona tal como se ve: el más frecuente."""
    r = pymupdf.Rect(caja) & pag.rect
    if r.is_empty or r.width < 1 or r.height < 1:
        return (1, 1, 1)
    pix = pag.get_pixmap(clip=r, dpi=144, alpha=False)
    px = np.frombuffer(pix.samples, np.uint8).reshape(-1, pix.n)[:, :3]
    colores, veces = np.unique(px // 16, axis=0, return_counts=True)
    fondo = px[(px // 16 == colores[veces.argmax()]).all(1)].mean(0)
    return tuple(round(float(v) / 255, 3) for v in fondo)


def _escribir(pag: pymupdf.Page, caja, texto: str, fondo, original: float | None, avisos: set) -> None:
    """Escribe el sustituto dentro de la caja, reduciendo el cuerpo si hace falta para no invadir lo vecino."""
    x0, y0, x1, y1 = caja
    ancho, alto = x1 - x0, y1 - y0
    cuerpo = min(original or alto * 0.75, alto * 0.85)
    cuerpo = min(cuerpo, ancho / max(pymupdf.get_text_length(texto, fontsize=1), 1e-6) * 0.98)
    if cuerpo < CUERPO_MINIMO:
        avisos.add("sustituto_pequeno")
    tinta = (0, 0, 0) if sum(fondo) > 1.5 else (1, 1, 1)
    # La línea base, a la altura en la que suele estar en la caja de un carácter.
    base = pymupdf.Point(x0, y1 - (alto - cuerpo) / 2 - cuerpo * 0.22)
    pag.insert_text(base, texto, fontsize=cuerpo, color=tinta)


def _imagenes(pdf: pymupdf.Document, zonas: dict[int, list]) -> dict[int, tuple[Image.Image, bool]]:
    """Pinta de negro, en los propios píxeles, las zonas que caen sobre cada imagen."""
    pintar: dict[int, list] = {}
    for n, cajas in zonas.items():
        pag = pdf[n]
        for info in pag.get_image_info(xrefs=True):
            m = pymupdf.Matrix(info["transform"])
            if not m.a * m.d - m.b * m.c:
                continue
            for caja in cajas:
                r = pymupdf.Rect(caja)
                q = [p * ~m for p in (r.tl, r.tr, r.br, r.bl)]
                xs, ys = [p.x for p in q], [p.y for p in q]
                if max(xs) > 0 and min(xs) < 1 and max(ys) > 0 and min(ys) < 1:
                    if not info["xref"]:
                        raise ErrorRedaccion(f"página {n + 1}: hay una imagen que no se puede modificar")
                    pintar.setdefault(info["xref"], []).append(
                        [(x * info["width"], y * info["height"]) for x, y in zip(xs, ys, strict=True)]
                    )
    salida = {}
    for xref, formas in pintar.items():
        mascara = pdf.xref_get_key(xref, "ImageMask")[1] == "true"
        pix = pymupdf.Pixmap(pdf, xref)
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        if pix.n not in (1, 3):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        img = Image.frombytes("L" if pix.n == 1 else "RGB", (pix.width, pix.height), pix.samples)
        lienzo = ImageDraw.Draw(img)
        # En una máscara, pintar es poner el punto a 255.
        negro = 255 if mascara else (0 if img.mode == "L" else (0, 0, 0))
        for f in formas:
            lienzo.polygon(f, fill=negro, outline=negro, width=2)
        salida[xref] = (img, mascara)
    return salida


def tachar(datos: bytes, *, tachaduras: list[dict]) -> tuple[dict, bytes]:
    """Elimina cada tachadura y escribe su sustituto. Devuelve un informe y el PDF nuevo.

    Cada tachadura es `{"zonas": [[página, x0, y0, x1, y1, origen], ...], "sustituto": "..."}`; sin
    sustituto, se tapa con una barra negra. Las coordenadas son las de `motor.extraccion`.

    Una zona de origen `ZONA` no corresponde a un texto: se elimina todo lo que la toca, texto y trazos, se
    pintan los píxeles de las imágenes y se comprueba que no queda nada antes de taparla.
    """
    avisos: set[str] = set()
    with pymupdf.open(stream=datos, filetype="pdf") as pdf:
        texto: dict[int, list] = {}
        imagen: dict[int, list] = {}
        escribir: dict[int, list] = {}
        dibujadas: dict[int, list] = {}
        for t in tachaduras:
            vistas = []
            for pagina, x0, y0, x1, y1, origen in t["zonas"]:
                caja = (x0, y0, x1, y1)
                if origen == ZONA:
                    dibujadas.setdefault(pagina, []).append(caja)
                    imagen.setdefault(pagina, []).append(caja)
                    escribir.setdefault(pagina, []).append([caja, origen, "", None])
                    continue
                # Bajo un dato leído de una imagen puede haber texto invisible, como la capa de un OCR previo.
                texto.setdefault(pagina, []).append(caja)
                if origen == RECONOCIDO:
                    imagen.setdefault(pagina, []).append(caja)
                if origen in ("t", RECONOCIDO):
                    vistas.append((pagina, caja, origen))
            for pagina, caja, origen in vistas:
                escribir.setdefault(pagina, []).append([caja, origen, "", None])
            if t["sustituto"] and vistas:
                # El sustituto se escribe una vez, en la zona visible más ancha.
                pagina, caja, _o = max(vistas, key=lambda v: v[1][2] - v[1][0])
                next(e for e in escribir[pagina] if e[0] == caja)[2] = t["sustituto"]
        modificadas = _imagenes(pdf, imagen)
        for n in sorted(set(texto) | set(escribir)):
            pag = pdf[n]
            giro = pag.rotation
            pag.set_rotation(0)  # se escribe en las coordenadas de la página sin girar
            for z in escribir.get(n, ()):  # el fondo, antes de tocar nada
                z[3] = (0, 0, 0) if z[1] in (RECONOCIDO, ZONA) else _fondo(pag, z[0])
            antes = _caracteres(pag)
            for caja in texto.get(n, ()):
                pag.add_redact_annot(_estrechar(caja), fill=False, cross_out=False)
            if texto.get(n):
                pag.apply_redactions(
                    images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE
                )
            if dibujadas.get(n):
                _eliminar_zonas(pag, dibujadas[n])
            _comprobar_posiciones(pag, antes)
            forma = pag.new_shape()
            for caja, origen, sustituto, fondo in escribir.get(n, ()):
                color = fondo if sustituto else (0, 0, 0)
                x0, y0, x1, y1 = caja
                # Sobre el texto, algo más estrecho para no tapar las líneas vecinas: el texto ya no está.
                # Sobre una imagen, entero, como lo pintado en sus píxeles.
                recorte = 0 if origen in (RECONOCIDO, ZONA) else 0.12 * (y1 - y0)
                forma.draw_rect(pymupdf.Rect(x0, y0 + recorte, x1, y1 - recorte))
                forma.finish(color=None, fill=color, width=0)
            forma.commit()
            for caja, _origen, sustituto, fondo in escribir.get(n, ()):
                if sustituto:
                    _escribir(pag, caja, sustituto, fondo, _cuerpo(antes, caja), avisos)
            pag.set_rotation(giro)
        intermedio = pdf.tobytes()
    with pikepdf.open(io.BytesIO(intermedio)) as pdf:
        for xref, (img, mascara) in modificadas.items():
            obj = pdf.get_object(xref, 0)
            if mascara:
                _escribir_mascara(obj, img)
            else:
                _escribir_imagen(obj, img, obj.get("/Filter") in (Name.DCTDecode, Name.JPXDecode))
        # Las capas vuelven a su estado: las que estaban ocultas, ocultas.
        capas = [o for o in pdf.objects if isinstance(o, Dictionary) and o.get("/Type") == Name.OCG]
        if capas:
            ocultas = [o for o in capas if str(o.get("/Name", "")).startswith(OCULTA)]
            pdf.Root.OCProperties = Dictionary(OCGs=Array(capas), D=Dictionary(OFF=Array(ocultas)))
        resultado = _guardar(pdf)
    informe = {
        "zonas": sum(len(z) for z in texto.values()),
        "imagenes": len(modificadas),
        "avisos": sorted(avisos),
    }
    return informe, resultado
