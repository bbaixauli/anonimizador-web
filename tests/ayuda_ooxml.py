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
