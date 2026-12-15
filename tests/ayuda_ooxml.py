"""Documentos Word de prueba, escritos a mano para controlar cada parte. El corpus trampa esconde los mismos datos
en todos los rincones del formato."""

import io
import zipfile

from PIL import Image, ImageDraw, ImageFont

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ESPACIOS = (
    f'xmlns:w="{W}" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"'
)
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
TIPO = "application/vnd.openxmlformats-officedocument.wordprocessingml"
DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def p(*runs: str, estilo: str = "") -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{estilo}"/></w:pPr>' if estilo else ""
    return f"<w:p>{ppr}{''.join(runs)}</w:p>"


def r(texto: str, propiedades: str = "") -> str:
    rpr = f"<w:rPr>{propiedades}</w:rPr>" if propiedades else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{texto}</w:t></w:r>'


def png_con_texto(texto: str) -> bytes:
    img = Image.new("RGB", (900, 160), "white")
    try:
        fuente = ImageFont.truetype("DejaVuSans.ttf", 64)
    except OSError:
        fuente = ImageFont.load_default(64)
    ImageDraw.Draw(img).text((30, 40), texto, fill="black", font=fuente)
    salida = io.BytesIO()
    img.save(salida, "PNG", pnginfo=None)
    return salida.getvalue()


def imagen(rid: str, descr: str = "", nombre: str = "Imagen 1") -> str:
    return (
        '<w:r><w:drawing><wp:inline><wp:extent cx="2743200" cy="487680"/>'
        f'<wp:docPr id="1" name="{nombre}" descr="{descr}"/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="{nombre}" descr="{descr}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="2743200" cy="487680"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
    )


def docx(cuerpo: str, *, partes: dict | None = None, relaciones: list | None = None, paquete: list | None = None,
         tipos: list | None = None, estilos: str = "", ajustes: str = "") -> bytes:  # fmt: skip
    """`relaciones`: (id, clase o tipo completo, destino[, "External"]) del documento principal.
    `paquete`: lo mismo para las del paquete. `partes`: nombre → contenido. `tipos`: (parte, tipo)."""
    partes = dict(partes or {})
    rels = [
        ("rIdEstilos", "styles", "styles.xml"),
        ("rIdAjustes", "settings", "settings.xml"),
        *(relaciones or []),
    ]
    seccion = "" if "<w:sectPr" in cuerpo else "<w:sectPr/>"
    partes["word/document.xml"] = (
        f"{DECL}<w:document {ESPACIOS}><w:body>{cuerpo}{seccion}</w:body></w:document>"
    )
    partes["word/styles.xml"] = f'{DECL}<w:styles xmlns:w="{W}">{estilos}</w:styles>'
    partes["word/settings.xml"] = (
        f'{DECL}<w:settings xmlns:w="{W}" {ESPACIOS[ESPACIOS.index("xmlns:r") :]}>{ajustes}</w:settings>'
    )
    partes["word/_rels/document.xml.rels"] = _rels(rels)
    partes["_rels/.rels"] = _rels([("rId1", "officeDocument", "word/document.xml"), *(paquete or [])])
    overrides = [
        ("word/document.xml", f"{TIPO}.document.main+xml"),
        ("word/styles.xml", f"{TIPO}.styles+xml"),
        ("word/settings.xml", f"{TIPO}.settings+xml"),
        *(tipos or []),
    ]
    partes["[Content_Types].xml"] = (
        f'{DECL}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="emf" ContentType="image/x-emf"/>'
        '<Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/>'
        + "".join(f'<Override PartName="/{n}" ContentType="{t}"/>' for n, t in overrides)
        + "</Types>"
    )
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", partes.pop("[Content_Types].xml"))
        for nombre, contenido in partes.items():
            z.writestr(nombre, contenido)
    return salida.getvalue()


def _rels(lista) -> str:
    filas = []
    for rid, clase, destino, *modo in lista:
        tipo = clase if "/" in clase else RT + clase
        externo = ' TargetMode="External"' if modo else ""
        filas.append(f'<Relationship Id="{rid}" Type="{tipo}" Target="{destino}"{externo}/>')
    return f'{DECL}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{"".join(filas)}</Relationships>'


def cambiar(datos: bytes, nombre: str, cambio) -> bytes:
    """El paquete con la parte `nombre` cambiada por `cambio(contenido)`."""
    partes = partes_de(datos)
    partes[nombre] = cambio(partes[nombre])
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        for n, contenido in partes.items():
            z.writestr(n, contenido)
    return salida.getvalue()


def partes_de(datos: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        return {n: z.read(n) for n in z.namelist()}


# --- Corpus trampa: los datos de LINEAS en todos los sitios donde Word puede guardarlos

NOMBRE, DNI, CORREO = "Ana Ruiz", "99000001H", "ana.ruiz@ejemplo.es"


def trampa() -> bytes:
    hoja = f'<w:hdr xmlns:w="{W}">{p(r("Expediente de "), r(NOMBRE))}</w:hdr>'
    pie = f'<w:ftr xmlns:w="{W}">{p(r(f"Contacto: {CORREO}"))}</w:ftr>'
    notas = f'<w:footnotes xmlns:w="{W}"><w:footnote w:id="1">{p(r(f"Según declara {NOMBRE}."))}</w:footnote></w:footnotes>'
    comentarios = (
        f'<w:comments xmlns:w="{W}"><w:comment w:id="0" w:author="{NOMBRE}" w:initials="AR">'
        f"{p(r(f'Revisar el DNI {DNI}'))}</w:comment></w:comments>"
    )
    cuadro = (
        '<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor><wp:docPr id="5" name="Cuadro"/>'
        '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        f"<wps:wsp><wps:txbx><w:txbxContent>{p(r('Firma: '), r(NOMBRE))}</w:txbxContent></wps:txbx></wps:wsp>"
        "</a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice>"
        f"<mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>{p(r('Firma: '), r(NOMBRE))}</w:txbxContent>"
        "</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>"
    )
    campo = (
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> HYPERLINK "mailto:{CORREO}" </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        + r("escribir")
        + '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    )
    objeto = (
        '<w:r><w:object><v:shape id="o1"><v:imagedata r:id="rIdEmf" o:title=""/></v:shape>'
        '<o:OLEObject Type="Embed" ProgID="Word.Document.12" ShapeID="o1" r:id="rIdOle"/></w:object></w:r>'
    )
    cuerpo = "".join(
        [
            # Repartido entre fragmentos con distinto formato.
            p(r("D. "), r("Juan Pé", "<w:b/>"), r("rez Gil", "<w:i/>"), r(f", con DNI {DNI}.")),
            (
                f'<w:tbl><w:tblPr><w:tblCaption w:val="Datos de {NOMBRE}"/></w:tblPr>'
                f"<w:tr><w:tc>{p(r('Interesada'))}</w:tc><w:tc>{p(r(NOMBRE))}</w:tc></w:tr></w:tbl>"
            ),
            p(
                '<w:commentRangeStart w:id="0"/>',
                r("Lugar: Albacete"),
                '<w:commentRangeEnd w:id="0"/><w:r><w:commentReference w:id="0"/></w:r>',
                '<w:r><w:footnoteReference w:id="1"/></w:r>',
            ),
            # Control de cambios: lo borrado no debe quedar; lo insertado sí, ocultado.
            p(
                f'<w:del w:id="1" w:author="{NOMBRE}" w:date="2026-01-01T00:00:00Z"><w:r><w:delText>{NOMBRE} y DNI {DNI}</w:delText></w:r></w:del>',
                f'<w:ins w:id="2" w:author="{NOMBRE}"><w:r><w:t>Compareció {NOMBRE}.</w:t></w:r></w:ins>',
            ),
            p(r("Correo: "), campo, f'<w:hyperlink r:id="rIdLink">{r(CORREO)}</w:hyperlink>'),
            p(r(f"Nota oculta: {NOMBRE}", "<w:vanish/>"), r("Texto visible.")),
            p(r(f"Oculto por estilo: {NOMBRE}"), estilo="Oculto"),
            p('<w:bookmarkStart w:id="0" w:name="Ana_Ruiz"/>', r("Marcador"), '<w:bookmarkEnd w:id="0"/>'),
            p(cuadro),
            p(imagen("rIdImg", descr=f"Fotografía de {NOMBRE}", nombre="ana_ruiz.png")),
            p(objeto),
        ]
    )
    estilos = '<w:style w:type="paragraph" w:styleId="Oculto"><w:name w:val="Oculto"/><w:rPr><w:vanish/></w:rPr></w:style>'
    ajustes = (
        f'<w:rsids><w:rsidRoot w:val="00A1B2C3"/></w:rsids><w:attachedTemplate r:id="rIdPlantilla"/>'
        f'<w:docVars><w:docVar w:name="interesada" w:val="{NOMBRE}"/></w:docVars>'
    )
    partes = {
        "word/header1.xml": f"{DECL}{hoja}",
        "word/footer1.xml": f"{DECL}{pie}",
        "word/footnotes.xml": f"{DECL}{notas}",
        "word/comments.xml": f"{DECL}{comentarios}",
        "word/people.xml": f'{DECL}<w15:people xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml"><w15:person w15:author="{NOMBRE}"/></w15:people>',
        "word/media/image1.png": png_con_texto(NOMBRE),
        "word/media/image2.emf": b"\x01\x00\x00\x00" + NOMBRE.encode("utf-16-le"),
        "word/embeddings/oleObject1.bin": NOMBRE.encode() * 10,
        "customXml/item1.xml": f"{DECL}<datos><interesada>{NOMBRE}</interesada></datos>",
        "word/settings.xml": "",
        "word/_rels/settings.xml.rels": _rels(
            [("rIdPlantilla", "attachedTemplate", "file:///C:/Users/aruiz/Plantilla.dotx", "External")]
        ),
        "docProps/core.xml": f'{DECL}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>{NOMBRE}</dc:creator></cp:coreProperties>',
        "docProps/app.xml": f'{DECL}<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Company>{NOMBRE} Asesores</Company></Properties>',
    }
    del partes["word/settings.xml"]
    relaciones = [
        ("rIdHdr", "header", "header1.xml"),
        ("rIdFtr", "footer", "footer1.xml"),
        ("rIdNotas", "footnotes", "footnotes.xml"),
        ("rIdCom", "comments", "comments.xml"),
        ("rIdPeople", "http://schemas.microsoft.com/office/2011/relationships/people", "people.xml"),
        ("rIdImg", "image", "media/image1.png"),
        ("rIdEmf", "image", "media/image2.emf"),
        ("rIdOle", "oleObject", "embeddings/oleObject1.bin"),
        ("rIdXml", "customXml", "../customXml/item1.xml"),
        ("rIdLink", "hyperlink", f"mailto:{CORREO}", "External"),
    ]
    paquete = [
        (
            "rId2",
            "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
            "docProps/core.xml",
        ),
        ("rId3", "extended-properties", "docProps/app.xml"),
    ]
    tipos = [
        ("word/header1.xml", f"{TIPO}.header+xml"),
        ("word/footer1.xml", f"{TIPO}.footer+xml"),
        ("word/footnotes.xml", f"{TIPO}.footnotes+xml"),
        ("word/comments.xml", f"{TIPO}.comments+xml"),
    ]
    cuerpo += '<w:sectPr><w:headerReference w:type="default" r:id="rIdHdr"/><w:footerReference w:type="default" r:id="rIdFtr"/></w:sectPr>'
    return docx(
        cuerpo,
        partes=partes,
        relaciones=relaciones,
        paquete=paquete,
        tipos=tipos,
        estilos=estilos,
        ajustes=ajustes,
    )


RESTOS = [NOMBRE, "Ruiz", DNI, CORREO, "aruiz", "Juan", "Pérez"]


# --- PowerPoint

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
TIPO_P = "application/vnd.openxmlformats-officedocument.presentationml"
ESPACIOS_P = (
    f'xmlns:p="{P}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def ap(*runs: str) -> str:
    return f"<a:p>{''.join(runs)}</a:p>"


def ar(texto: str, propiedades: str = "") -> str:
    return f'<a:r><a:rPr lang="es-ES"{propiedades}/><a:t>{texto}</a:t></a:r>'


def caja(n: int, *parrafos: str, nombre: str = "Texto", descr: str = "") -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="{nombre}" descr="{descr}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="457200" y="457200"/><a:ext cx="8000000" cy="800000"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{''.join(parrafos)}</p:txBody></p:sp>"
    )


def diapositiva(*formas: str, oculta: bool = False, nombre: str = "") -> str:
    mostrar = ' show="0"' if oculta else ""
    return (
        f"{DECL}<p:sld {ESPACIOS_P}{mostrar}><p:cSld{f' name="{nombre}"' if nombre else ''}><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        f"{''.join(formas)}</p:spTree></p:cSld></p:sld>"
    )


def pptx(diapositivas: list[tuple[str, list]], *, partes: dict | None = None, tipos: list | None = None,
         paquete: list | None = None, relaciones: list | None = None, patron: str = "") -> bytes:  # fmt: skip
    """`diapositivas`: (XML, relaciones de la diapositiva). Lleva un patrón y un diseño mínimos."""
    partes = dict(partes or {})
    rels_pres = [("rIdPatron", "slideMaster", "slideMasters/slideMaster1.xml"), *(relaciones or [])]
    ids, overrides = [], [("ppt/presentation.xml", f"{TIPO_P}.presentation.main+xml")]
    for i, (xml, rels) in enumerate(diapositivas, start=1):
        partes[f"ppt/slides/slide{i}.xml"] = xml
        partes[f"ppt/slides/_rels/slide{i}.xml.rels"] = _rels(
            [("rIdDiseno", "slideLayout", "../slideLayouts/slideLayout1.xml"), *rels]
        )
        rels_pres.append((f"rIdS{i}", "slide", f"slides/slide{i}.xml"))
        ids.append(f'<p:sldId id="{255 + i}" r:id="rIdS{i}"/>')
        overrides.append((f"ppt/slides/slide{i}.xml", f"{TIPO_P}.slide+xml"))
    arbol = (
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        f"<p:grpSpPr/>{patron}</p:spTree></p:cSld>"
    )
    partes["ppt/slideMasters/slideMaster1.xml"] = (
        f'{DECL}<p:sldMaster {ESPACIOS_P}>{arbol}<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
        'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
        'folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rIdD1"/></p:sldLayoutIdLst>'
        "</p:sldMaster>"
    )
    partes["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels(
        [("rIdD1", "slideLayout", "../slideLayouts/slideLayout1.xml")]
    )
    partes["ppt/slideLayouts/slideLayout1.xml"] = (
        f"{DECL}<p:sldLayout {ESPACIOS_P}>{arbol.replace(patron, '')}</p:sldLayout>"
    )
    partes["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _rels(
        [("rIdP", "slideMaster", "../slideMasters/slideMaster1.xml")]
    )
    overrides += [
        ("ppt/slideMasters/slideMaster1.xml", f"{TIPO_P}.slideMaster+xml"),
        ("ppt/slideLayouts/slideLayout1.xml", f"{TIPO_P}.slideLayout+xml"),
        *(tipos or []),
    ]
    partes["ppt/presentation.xml"] = (
        f'{DECL}<p:presentation {ESPACIOS_P}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rIdPatron"/>'
        f'</p:sldMasterIdLst><p:sldIdLst>{"".join(ids)}</p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/>'
        '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
    )
    partes["ppt/_rels/presentation.xml.rels"] = _rels(rels_pres)
    partes["_rels/.rels"] = _rels([("rId1", "officeDocument", "ppt/presentation.xml"), *(paquete or [])])
    partes["[Content_Types].xml"] = (
        f'{DECL}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>'
        + "".join(f'<Override PartName="/{n}" ContentType="{t}"/>' for n, t in overrides)
        + "</Types>"
    )
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", partes.pop("[Content_Types].xml"))
        for nombre, contenido in partes.items():
            z.writestr(nombre, contenido)
    return salida.getvalue()


def imagen_p(n: int, rid: str, *, recorte: str = "", descr: str = "") -> str:
    return (
        f'<p:pic><p:nvPicPr><p:cNvPr id="{n}" name="Imagen {n}" descr="{descr}"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rid}"/>{recorte}<a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        '<p:spPr><a:xfrm><a:off x="457200" y="3000000"/><a:ext cx="4000000" cy="700000"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    )


def png_dos_mitades(izquierda: str, derecha: str) -> bytes:
    """Una imagen con un texto a cada lado: se recorta la mitad derecha."""
    img = Image.new("RGB", (1800, 160), "white")
    try:
        fuente = ImageFont.truetype("DejaVuSans.ttf", 64)
    except OSError:
        fuente = ImageFont.load_default(64)
    dibujo = ImageDraw.Draw(img)
    dibujo.text((30, 40), izquierda, fill="black", font=fuente)
    dibujo.text((930, 40), derecha, fill="black", font=fuente)
    salida = io.BytesIO()
    img.save(salida, "PNG")
    return salida.getvalue()


def trampa_pptx() -> bytes:
    tabla = (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="Tabla"/><p:cNvGraphicFramePr/><p:nvPr/>'
        '</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="6000000" cy="700000"/></p:xfrm><a:graphic>'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblGrid>'
        '<a:gridCol w="3000000"/><a:gridCol w="3000000"/></a:tblGrid><a:tr h="370840">'
        f"<a:tc><a:txBody><a:bodyPr/>{ap(ar('Interesada'))}</a:txBody></a:tc>"
        f"<a:tc><a:txBody><a:bodyPr/>{ap(ar(NOMBRE))}</a:txBody></a:tc></a:tr></a:tbl></a:graphicData></a:graphic>"
        "</p:graphicFrame>"
    )
    grafico = (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="6" name="Gráfico"/><p:cNvGraphicFramePr/><p:nvPr/>'
        '</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="6000000" cy="3000000"/></p:xfrm><a:graphic>'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rIdGraf"/>'
        "</a:graphicData></a:graphic></p:graphicFrame>"
    )
    video = (
        '<p:pic><p:nvPicPr><p:cNvPr id="7" name="Vídeo"/><p:cNvPicPr/><p:nvPr><a:videoFile r:link="rIdVideo"/>'
        '</p:nvPr></p:nvPicPr><p:blipFill><a:blip r:embed="rIdImg"/></p:blipFill><p:spPr/></p:pic>'
    )
    etiquetas = '<p:custDataLst><p:tags r:id="rIdTags"/></p:custDataLst>'
    primera = diapositiva(
        caja(2, ap(ar("D. "), ar("Juan Pé", ' b="1"'), ar("rez Gil", ' i="1"'), ar(f", DNI {DNI}"))),
        caja(
            3,
            ap(ar(f"Contacto: {CORREO}")),
            ap('<a:r><a:rPr lang="es-ES"><a:hlinkClick r:id="rIdLink"/></a:rPr><a:t>escribir</a:t></a:r>'),
        ),
        tabla,
        imagen_p(5, "rIdImg", recorte='<a:srcRect r="50000"/>', descr=f"Foto de {NOMBRE}"),
        grafico,
        video,
        nombre=f"Caso {NOMBRE}",
    )
    primera = primera.replace("<p:nvPr/></p:nvSpPr>", f"<p:nvPr>{etiquetas}</p:nvPr></p:nvSpPr>", 1)
    oculta = diapositiva(caja(2, ap(ar(f"Borrador: {NOMBRE}, {DNI}"))), oculta=True)
    notas = (
        f'{DECL}<p:notes {ESPACIOS_P}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
        f"<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{caja(2, ap(ar(f'Recordar llamar a {NOMBRE}')))}</p:spTree></p:cSld></p:notes>"
    )
    comentarios = (
        f'{DECL}<p:cmLst {ESPACIOS_P}><p:cm authorId="0" idx="1"><p:pos x="10" y="10"/>'
        f"<p:text>Revisar el DNI {DNI}</p:text></p:cm></p:cmLst>"
    )
    autores = f'{DECL}<p:cmAuthorLst {ESPACIOS_P}><p:cmAuthor id="0" name="{NOMBRE}" initials="AR" lastIdx="1" clrIdx="0"/></p:cmAuthorLst>'
    tags = f'{DECL}<p:tagLst {ESPACIOS_P}><p:tag name="interesada" val="{NOMBRE}"/></p:tagLst>'
    chart = (
        f'{DECL}<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><c:chart>'
        f"<c:title><c:tx><c:rich><a:bodyPr/>{ap(ar(f'Pagos a {NOMBRE}'))}</c:rich></c:tx></c:title>"
        '<c:plotArea><c:barChart><c:ser><c:idx val="0"/><c:cat><c:strRef><c:f>Hoja1!$A$2</c:f><c:strCache>'
        f'<c:ptCount val="1"/><c:pt idx="0"><c:v>{NOMBRE}</c:v></c:pt></c:strCache></c:strRef></c:cat>'
        '<c:val><c:numRef><c:f>Hoja1!$B$2</c:f><c:numCache><c:ptCount val="1"/><c:pt idx="0"><c:v>1200</c:v>'
        "</c:pt></c:numCache></c:numRef></c:val></c:ser></c:barChart></c:plotArea></c:chart>"
        '<c:externalData r:id="rIdDatos"/></c:chartSpace>'
    )
    rels = [
        ("rIdNotas", "notesSlide", "../notesSlides/notesSlide1.xml"),
        ("rIdCom", "comments", "../comments/comment1.xml"),
        ("rIdImg", "image", "../media/image1.png"),
        ("rIdGraf", "chart", "../charts/chart1.xml"),
        ("rIdTags", "tags", "../tags/tag1.xml"),
        ("rIdLink", "hyperlink", f"mailto:{CORREO}", "External"),
        ("rIdVideo", "video", "file:///C:/Users/aruiz/video.mp4", "External"),
    ]
    partes = {
        "ppt/notesSlides/notesSlide1.xml": notas,
        "ppt/comments/comment1.xml": comentarios,
        "ppt/commentAuthors.xml": autores,
        "ppt/tags/tag1.xml": tags,
        "ppt/media/image1.png": png_dos_mitades("Sin datos", NOMBRE),
        "ppt/charts/chart1.xml": chart,
        "ppt/charts/_rels/chart1.xml.rels": _rels([("rIdDatos", "package", "../embeddings/Hoja1.xlsx")]),
        "ppt/embeddings/Hoja1.xlsx": NOMBRE.encode() * 20,
        "docProps/core.xml": f'{DECL}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>{NOMBRE}</dc:creator></cp:coreProperties>',
    }
    tipos = [
        ("ppt/notesSlides/notesSlide1.xml", f"{TIPO_P}.notesSlide+xml"),
        ("ppt/comments/comment1.xml", f"{TIPO_P}.comments+xml"),
        ("ppt/commentAuthors.xml", f"{TIPO_P}.commentAuthors+xml"),
        ("ppt/tags/tag1.xml", f"{TIPO_P}.tags+xml"),
        ("ppt/charts/chart1.xml", "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"),
    ]
    patron = caja(9, ap(ar(f"Preparado por {NOMBRE}")), nombre="Pie")
    return pptx(
        [(primera, rels), (oculta, [])],
        partes=partes,
        tipos=tipos,
        relaciones=[("rIdAutores", "commentAuthors", "commentAuthors.xml")],
        paquete=[
            (
                "rId2",
                "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
                "docProps/core.xml",
            )
        ],
        patron=patron,
    )


# --- Excel

X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
TIPO_X = "application/vnd.openxmlformats-officedocument.spreadsheetml"
ESPACIOS_X = f'xmlns="{X}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
TIPO_GRAFICO = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"


def hoja(filas: str, extra: str = "", antes: str = "") -> str:
    """`antes` va delante de los datos (columnas); `extra`, detrás, en el orden del esquema."""
    return f"{DECL}<worksheet {ESPACIOS_X}>{antes}<sheetData>{filas}</sheetData>{extra}</worksheet>"


def fila(n: int, *celdas: str, atributos: str = "") -> str:
    return f'<row r="{n}"{atributos}>{"".join(celdas)}</row>'


def texto_x(ref: str, texto: str) -> str:
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{texto}</t></is></c>'


def xlsx(hojas: list[tuple[str, str, list]], *, compartidos: list[str] | None = None, libro: str = "",
         despues: str = "", partes: dict | None = None, tipos: list | None = None,
         relaciones: list | None = None, paquete: list | None = None, estilos: str = "") -> bytes:  # fmt: skip
    """`hojas`: (nombre[:estado], XML, relaciones de la hoja). `compartidos`: textos de sharedStrings.xml (XML de
    cada `<si>`). `libro`: XML del libro delante de `<sheets>`; `despues`, detrás."""
    partes = dict(partes or {})
    rels_libro = [("rIdEstilos", "styles", "styles.xml"), *(relaciones or [])]
    overrides = [("xl/workbook.xml", f"{TIPO_X}.sheet.main+xml"), ("xl/styles.xml", f"{TIPO_X}.styles+xml")]
    entradas = []
    for i, (nombre, xml, rels) in enumerate(hojas, start=1):
        nombre, _, estado = nombre.partition(":")
        partes[f"xl/worksheets/sheet{i}.xml"] = xml
        if rels:
            partes[f"xl/worksheets/_rels/sheet{i}.xml.rels"] = _rels(rels)
        rels_libro.append((f"rIdH{i}", "worksheet", f"worksheets/sheet{i}.xml"))
        overrides.append((f"xl/worksheets/sheet{i}.xml", f"{TIPO_X}.worksheet+xml"))
        estado = f' state="{estado}"' if estado else ""
        entradas.append(f'<sheet name="{nombre}" sheetId="{i}"{estado} r:id="rIdH{i}"/>')
    if compartidos is not None:
        partes["xl/sharedStrings.xml"] = (
            f'{DECL}<sst {ESPACIOS_X} count="{len(compartidos)}" uniqueCount="{len(compartidos)}">'
            + "".join(f"<si>{s}</si>" for s in compartidos)
            + "</sst>"
        )
        rels_libro.append(("rIdTextos", "sharedStrings", "sharedStrings.xml"))
        overrides.append(("xl/sharedStrings.xml", f"{TIPO_X}.sharedStrings+xml"))
    partes["xl/workbook.xml"] = (
        f"{DECL}<workbook {ESPACIOS_X} "
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        f'xmlns:x15ac="http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac">{libro}'
        f"<sheets>{''.join(entradas)}</sheets>{despues}</workbook>"
    )
    partes["xl/styles.xml"] = (
        f'{DECL}<styleSheet xmlns="{X}">{estilos or '<cellXfs count="1"><xf numFmtId="0"/></cellXfs>'}'
        "</styleSheet>"
    )
    partes["xl/_rels/workbook.xml.rels"] = _rels(rels_libro)
    partes["_rels/.rels"] = _rels([("rId1", "officeDocument", "xl/workbook.xml"), *(paquete or [])])
    overrides += tipos or []
    partes["[Content_Types].xml"] = (
        f'{DECL}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="vml" ContentType="application/vnd.openxmlformats-officedocument.vmlDrawing"/>'
        + "".join(f'<Override PartName="/{n}" ContentType="{t}"/>' for n, t in overrides)
        + "</Types>"
    )
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", partes.pop("[Content_Types].xml"))
        for nombre, contenido in partes.items():
            z.writestr(nombre, contenido)
    return salida.getvalue()


ESTILO_FECHA = '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14" applyNumberFormat="1"/></cellXfs>'


def trampa_xlsx() -> bytes:
    """Los mismos datos, en todos los sitios donde Excel puede guardarlos."""
    compartidos = [
        "<t>Nombre</t>",
        "<t>DNI</t>",
        f'<t>{NOMBRE}</t><rPh sb="0" eb="3"><t>Ruiz</t></rPh><phoneticPr fontId="0"/>',
    ]
    filas = (
        fila(1, '<c r="A1" t="s"><v>0</v></c>', '<c r="B1" t="s"><v>1</v></c>', texto_x("C1", "Correo"),
             texto_x("D1", "Teléfono"), texto_x("E1", "Alta"), texto_x("F1", "Copia"), texto_x("G1", "Letras"))
        + fila(2, '<c r="A2" t="s"><v>2</v></c>', texto_x("B2", DNI),
               f'<c r="C2" t="str"><f>"ana.ruiz"&amp;"@ejemplo.es"</f><v>{CORREO}</v></c>',
               '<c r="D2"><v>612345678</v></c>', '<c r="E2" s="1"><v>29295</v></c>',
               f'<c r="F2" t="str"><f>A2</f><v>{NOMBRE}</v></c>',
               '<c r="G2"><f>LEN("Ana Ruiz")</f><v>8</v></c>')
        + fila(3, '<c r="A3" t="inlineStr"><is><r><t xml:space="preserve">Juan </t></r><r><rPr><b/></rPr>'
                  "<t>Pérez Gil</t></r></is></c>", texto_x("B3", "Sin DNI"))
        + fila(4, texto_x("A4", f"Antes: {NOMBRE}"), atributos=' hidden="1"')
    )  # fmt: skip
    extra = (
        '<autoFilter ref="A1:G4"><filterColumn colId="0"><filters><filter val="Ana Ruiz"/></filters>'
        "</filterColumn></autoFilter>"
        '<conditionalFormatting sqref="A2"><cfRule type="expression" priority="1"><formula>A2="Ana Ruiz"</formula>'
        "</cfRule></conditionalFormatting>"
        '<dataValidations count="1"><dataValidation type="list" sqref="A5" prompt="Elige a Ana Ruiz">'
        '<formula1>"Ana Ruiz,Otra"</formula1></dataValidation></dataValidations>'
        '<hyperlinks><hyperlink ref="C2" r:id="rIdCorreo" display="ana.ruiz@ejemplo.es"/></hyperlinks>'
        '<pageSetup r:id="rIdImpresora"/>'
        f"<headerFooter><oddHeader>&amp;LExpediente de {NOMBRE}</oddHeader></headerFooter>"
        '<drawing r:id="rIdDibujo"/><legacyDrawing r:id="rIdVml"/>'
        '<tableParts count="1"><tablePart r:id="rIdTabla"/></tableParts>'
    )
    rels_hoja = [
        ("rIdCorreo", "hyperlink", f"mailto:{CORREO}", "External"),
        ("rIdImpresora", "printerSettings", "../printerSettings/printerSettings1.bin"),
        ("rIdDibujo", "drawing", "../drawings/drawing1.xml"),
        ("rIdVml", "vmlDrawing", "../drawings/vmlDrawing1.vml"),
        ("rIdComentarios", "comments", "../comments1.xml"),
        ("rIdTabla", "table", "../tables/table1.xml"),
        ("rIdDinamica", "pivotTable", "../pivotTables/pivotTable1.xml"),
    ]
    oculta = hoja(fila(1, texto_x("A1", f"Juan Pérez Gil, {DNI}")))
    tabla = (
        f'{DECL}<table xmlns="{X}" id="1" name="Tabla_Ana_Ruiz" displayName="Tabla_Ana_Ruiz" ref="A1:B3">'
        '<autoFilter ref="A1:B3"/><tableColumns count="2"><tableColumn id="1" name="Nombre">'
        '<calculatedColumnFormula>"Ana Ruiz"</calculatedColumnFormula></tableColumn>'
        '<tableColumn id="2" name="DNI"/></tableColumns></table>'
    )
    xdr = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    ancla = "<xdr:twoCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>6</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>4</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>10</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>"
    dibujo = (
        f'{DECL}<xdr:wsDr xmlns:xdr="{xdr}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        f'{ancla}<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="2" name="Nota"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr><xdr:spPr/>'
        f"<xdr:txBody><a:bodyPr/>{ap(ar(f'Responsable: {NOMBRE}'))}</xdr:txBody></xdr:sp><xdr:clientData/></xdr:twoCellAnchor>"
        f'{ancla}<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="3" name="Foto" descr="Foto de {NOMBRE}"/><xdr:cNvPicPr/></xdr:nvPicPr>'
        '<xdr:blipFill><a:blip r:embed="rIdImagen"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr/></xdr:pic><xdr:clientData/></xdr:twoCellAnchor>'
        f'{ancla}<xdr:graphicFrame><xdr:nvGraphicFramePr><xdr:cNvPr id="4" name="Gráfico"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>'
        '<xdr:xfrm/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        '<c:chart r:id="rIdGrafico"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>'
        "</xdr:wsDr>"
    )  # fmt: skip
    grafico = (
        f'{DECL}<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:chart>'
        f"<c:title><c:tx><c:rich><a:bodyPr/>{ap(ar(f'Pagos a {NOMBRE}'))}</c:rich></c:tx></c:title>"
        '<c:plotArea><c:barChart><c:ser><c:idx val="0"/><c:tx><c:strRef><c:f>\'Expediente Ana Ruiz\'!$A$2</c:f>'
        f'<c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>{NOMBRE}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
        '<c:cat><c:strRef><c:f>Oculta!$A$1:$A$2</c:f><c:strCache><c:ptCount val="2"/>'
        f'<c:pt idx="0"><c:v>{NOMBRE}</c:v></c:pt><c:pt idx="1"><c:v>Juan Pérez Gil</c:v></c:pt></c:strCache></c:strRef></c:cat>'
        '<c:val><c:numRef><c:f>Oculta!$B$1:$B$2</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val="2"/>'
        '<c:pt idx="0"><c:v>1200</c:v></c:pt><c:pt idx="1"><c:v>800</c:v></c:pt></c:numCache></c:numRef></c:val>'
        "</c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>"
    )  # fmt: skip
    comentarios = (
        f'{DECL}<comments xmlns="{X}"><authors><author>aruiz</author></authors><commentList>'
        f'<comment ref="A2" authorId="0"><text><t>Revisar el DNI {DNI}</t></text></comment></commentList></comments>'
    )
    cache = (
        f'{DECL}<pivotCacheDefinition {ESPACIOS_X} r:id="rIdRegistros"><cacheSource type="worksheet">'
        '<worksheetSource ref="A1:B2" sheet="Oculta"/></cacheSource><cacheFields count="1"><cacheField name="Nombre">'
        f'<sharedItems><s v="{NOMBRE}"/></sharedItems></cacheField></cacheFields></pivotCacheDefinition>'
    )
    libro = (
        '<fileSharing userName="aruiz" readOnlyRecommended="1"/>'
        '<mc:AlternateContent><mc:Choice Requires="x15"><x15ac:absPath url="C:\\Users\\aruiz\\Documents\\"/>'
        '</mc:Choice></mc:AlternateContent><bookViews><workbookView activeTab="1"/></bookViews>'
    )
    despues = (
        '<externalReferences><externalReference r:id="rIdExterno"/></externalReferences>'
        f'<definedNames><definedName name="Titular">"{NOMBRE}"</definedName>'
        '<definedName name="_xlnm.Print_Area" localSheetId="0">\'Expediente Ana Ruiz\'!$A$1:$G$4</definedName>'
        '</definedNames><pivotCaches><pivotCache cacheId="1" r:id="rIdCache"/></pivotCaches>'
    )
    partes = {
        "xl/tables/table1.xml": tabla,
        "xl/drawings/drawing1.xml": dibujo,
        "xl/drawings/_rels/drawing1.xml.rels": _rels(
            [("rIdImagen", "image", "../media/image1.png"), ("rIdGrafico", "chart", "../charts/chart1.xml")]
        ),
        "xl/media/image1.png": png_con_texto(NOMBRE),
        "xl/charts/chart1.xml": grafico,
        "xl/drawings/vmlDrawing1.vml": f"<xml><v:shape><x:ClientData><x:Row>1</x:Row></x:ClientData>{NOMBRE}</v:shape></xml>",
        "xl/comments1.xml": comentarios,
        "xl/printerSettings/printerSettings1.bin": f"Impresora de {NOMBRE}".encode("utf-16-le"),
        "xl/pivotTables/pivotTable1.xml": f'{DECL}<pivotTableDefinition {ESPACIOS_X} name="Dinámica {NOMBRE}" cacheId="1"/>',
        "xl/pivotCache/pivotCacheDefinition1.xml": cache,
        "xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels": _rels(
            [("rIdRegistros", "pivotCacheRecords", "pivotCacheRecords1.xml")]
        ),
        "xl/pivotCache/pivotCacheRecords1.xml": f'{DECL}<pivotCacheRecords {ESPACIOS_X}><r><s v="{DNI}"/></r></pivotCacheRecords>',
        "xl/externalLinks/externalLink1.xml": f'{DECL}<externalLink {ESPACIOS_X}><externalBook r:id="rIdLibro"><sheetDataSet><sheetData sheetId="0"><row r="1"><cell r="A1" t="str"><v>{NOMBRE}</v></cell></row></sheetData></sheetDataSet></externalBook></externalLink>',
        "xl/connections.xml": f'{DECL}<connections {ESPACIOS_X}><connection id="1" name="Censo"><dbPr connection="Server=bd;User ID=aruiz;Filter={DNI}"/></connection></connections>',
        "xl/calcChain.xml": f'{DECL}<calcChain {ESPACIOS_X}><c r="C2" i="1"/></calcChain>',
        "docProps/core.xml": f'{DECL}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>aruiz</dc:creator></cp:coreProperties>',
    }  # fmt: skip
    tipos = [
        ("xl/tables/table1.xml", f"{TIPO_X}.table+xml"),
        ("xl/drawings/drawing1.xml", "application/vnd.openxmlformats-officedocument.drawing+xml"),
        ("xl/charts/chart1.xml", TIPO_GRAFICO),
        ("xl/comments1.xml", f"{TIPO_X}.comments+xml"),
        ("xl/pivotTables/pivotTable1.xml", f"{TIPO_X}.pivotTable+xml"),
        ("xl/pivotCache/pivotCacheDefinition1.xml", f"{TIPO_X}.pivotCacheDefinition+xml"),
        ("xl/pivotCache/pivotCacheRecords1.xml", f"{TIPO_X}.pivotCacheRecords+xml"),
        ("xl/externalLinks/externalLink1.xml", f"{TIPO_X}.externalLink+xml"),
        ("xl/connections.xml", f"{TIPO_X}.connections+xml"),
        ("xl/calcChain.xml", f"{TIPO_X}.calcChain+xml"),
    ]
    return xlsx(
        [(f"Expediente {NOMBRE}", hoja(filas, extra), rels_hoja), ("Oculta:hidden", oculta, [])],
        compartidos=compartidos,
        libro=libro,
        despues=despues,
        partes=partes,
        tipos=tipos,
        relaciones=[
            ("rIdExterno", "externalLink", "externalLinks/externalLink1.xml"),
            ("rIdCache", "pivotCacheDefinition", "pivotCache/pivotCacheDefinition1.xml"),
            ("rIdConexiones", "connections", "connections.xml"),
            ("rIdCalculo", "calcChain", "calcChain.xml"),
        ],
        paquete=[
            (
                "rId2",
                "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
                "docProps/core.xml",
            )
        ],
        estilos=ESTILO_FECHA,
    )
