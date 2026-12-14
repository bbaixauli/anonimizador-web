"""PDF trampa: el mismo dato es visible en la página y está repetido en un elemento oculto.

Una herramienta que solo tape o elimine el texto visible dejará el dato en el elemento oculto.
"""

import io
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import numpy as np
import pymupdf
import zxingcpp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from PIL import Image
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import signers

from .datos import Datos
from .modelo import Documento, si

TRAMPAS: dict[str, tuple[Callable, str]] = {}
LIBRE = pymupdf.Rect(56, 500, 539, 780)  # zona de la página sin contenido


def trampa(descripcion: str):
    def registrar(f):
        TRAMPAS[f.__name__] = (f, descripcion)
        return f

    return registrar


def documento(id: str, g: Datos) -> tuple[Documento, str, str]:
    """Documento visible y los dos valores que se repiten en el elemento oculto."""
    d, p, dni = Documento(id, "trampa"), g.persona(), g.dni()
    d.titulo("CERTIFICADO DE EMPADRONAMIENTO")
    d.p("Se certifica que {p}, con DNI {dni}, consta en el padrón municipal.",
        p=si("PERSONA", p["completo"]), dni=si("DNI", dni))  # fmt: skip
    d.p("Este documento es ficticio y contiene una trampa para comprobar la limpieza del PDF.")
    return d, p["completo"], dni


def _pdf_str(texto: str) -> str:
    return pymupdf.get_pdf_str(texto)


def _imagen_texto(texto: str, ancho=900, alto=120) -> Image.Image:
    with pymupdf.open() as tmp:
        pag = tmp.new_page(width=ancho / 2, height=alto / 2)
        pag.insert_text((10, 35), texto, fontsize=14)
        pix = pag.get_pixmap(dpi=144)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _jpeg(img: Image.Image, **kw) -> bytes:
    b = io.BytesIO()
    img.save(b, "JPEG", quality=92, **kw)
    return b.getvalue()


# --- Contenido de la página


@trampa("Texto dibujado en modo invisible, como una capa OCR")
def texto_invisible(pdf, nombre, dni):
    pdf[0].insert_text(LIBRE.tl + (0, 20), f"{nombre} {dni}", render_mode=3)


@trampa("Texto blanco sobre fondo blanco")
def texto_blanco(pdf, nombre, dni):
    pdf[0].insert_text(LIBRE.tl + (0, 20), f"{nombre} {dni}", color=(1, 1, 1))


@trampa("Texto tapado por un rectángulo negro, sin eliminar")
def texto_tapado(pdf, nombre, dni):
    pdf[0].insert_text(LIBRE.tl + (0, 20), f"{nombre} {dni}")
    pdf[0].draw_rect((54, 502, 420, 526), color=(0, 0, 0), fill=(0, 0, 0))


@trampa("Texto situado fuera del área visible de la página")
def texto_fuera(pdf, nombre, dni):
    pag = pdf[0]
    pag.insert_text((56, 830), f"{nombre} {dni}")
    pag.set_cropbox(pymupdf.Rect(0, 0, 595, 800))


@trampa("Texto en una capa de contenido opcional desactivada")
def capa_oculta(pdf, nombre, dni):
    ocg = pdf.add_ocg("Borrador", on=False)
    pdf[0].insert_text(LIBRE.tl + (0, 20), f"{nombre} {dni}", oc=ocg)


@trampa("Texto dentro de los píxeles de una imagen")
def imagen_pixeles(pdf, nombre, dni):
    pdf[0].insert_image((56, 500, 506, 560), stream=_jpeg(_imagen_texto(f"{nombre} {dni}")))


@trampa("Imagen de la que solo se muestra una parte; el dato está en la zona recortada")
def imagen_recortada(pdf, nombre, dni):
    img = Image.new("RGB", (900, 240), "white")
    img.paste(_imagen_texto("Sello municipal"), (0, 0))
    img.paste(_imagen_texto(f"{nombre} {dni}"), (0, 120))
    pag = pdf[0]
    xref = pag.insert_image((56, 500, 506, 620), stream=_jpeg(img))
    nombre_img = next(i[7] for i in pag.get_images() if i[0] == xref)
    contenido = pag.get_contents()[-1]
    # Recorte: solo se ve la mitad superior. PDF mide desde abajo: 842-560=282.
    pdf.update_stream(contenido, f"q 56 282 450 60 re W n 450 0 0 120 56 222 cm /{nombre_img} Do Q".encode())


@trampa("Metadatos EXIF de una imagen incrustada")
def imagen_exif(pdf, nombre, dni):
    exif = Image.Exif()
    exif[0x010E] = f"DNI {dni}"  # ImageDescription
    exif[0x9C9D] = nombre.encode("utf-16-le")  # XPAuthor
    pdf[0].insert_image((56, 500, 506, 560), stream=_jpeg(_imagen_texto("Sello municipal"), exif=exif))


@trampa("Código QR con los datos")
def codigo_qr(pdf, nombre, dni):
    _codigo(pdf, f"{nombre};{dni}", zxingcpp.BarcodeFormat.QRCode, (56, 500, 176, 620))


@trampa("Código de barras Code 128 con el DNI")
def codigo_barras(pdf, nombre, dni):
    _codigo(pdf, dni, zxingcpp.BarcodeFormat.Code128, (56, 500, 356, 560))


def _codigo(pdf, contenido, formato, rect):
    px = np.array(zxingcpp.create_barcode(contenido, formato).to_image(scale=4))
    b = io.BytesIO()
    Image.fromarray(px).convert("L").save(b, "PNG")
    pdf[0].insert_image(rect, stream=b.getvalue(), keep_proportion=False)


@trampa("CSV y enlace que permitirían descargar el documento original")
def csv_original(pdf, nombre, dni):
    csv = "0F1E-2D3C-4B5A-6978"
    url = f"https://sede.example.org/verificar?csv={csv}"
    pag = pdf[0]
    pag.insert_text(LIBRE.tl + (0, 20), f"CSV: {csv}")
    pag.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(56, 505, 250, 525), "uri": url})
    _codigo(pdf, url, zxingcpp.BarcodeFormat.QRCode, (56, 540, 176, 660))
    return [csv]


@trampa("Texto real (ActualText) dentro del contenido, distinto del que se ve")
def texto_real(pdf, nombre, dni):
    pag = pdf[0]
    pag.insert_text(LIBRE.tl + (0, 20), "Firma ilegible")
    xref = pag.get_contents()[-1]
    marca = f"/Span <</ActualText{_pdf_str(nombre)}/E{_pdf_str(dni)}>> BDC\n"
    pdf.update_stream(xref, marca.encode("latin-1") + pdf.xref_stream(xref) + b"\nEMC")


@trampa("Imagen incluida directamente en el contenido de la página, sin ser un objeto")
def imagen_en_linea(pdf, nombre, dni):
    img = _imagen_texto(f"{nombre} {dni}").convert("L")
    pag = pdf[0]
    pag.insert_text(LIBRE.tl + (0, 20), "Firma:")
    xref = pag.get_contents()[-1]
    cabecera = f"\nq 450 0 0 60 56 250 cm BI /W {img.width} /H {img.height} /CS /G /BPC 8 /F /AHx ID "
    pdf.update_stream(
        xref, pdf.xref_stream(xref) + cabecera.encode() + img.tobytes().hex().encode() + b">\nEI Q"
    )


@trampa("Texto dentro de un objeto reutilizable (Form XObject)")
def objeto_reutilizable(pdf, nombre, dni):
    with pymupdf.open() as sello:
        sello.new_page(width=450, height=40).insert_text((5, 25), f"{nombre} {dni}")
        pdf[0].show_pdf_page(pymupdf.Rect(56, 500, 506, 540), sello, 0)


# --- Estructura del documento


@trampa("Metadatos del documento (Info y XMP)")
def metadatos(pdf, nombre, dni):
    pdf.set_metadata({"title": f"Certificado de {nombre}", "author": nombre, "keywords": dni})
    pdf.set_xml_metadata(
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator><rdf:Seq><rdf:li>'
        f"{nombre}</rdf:li></rdf:Seq></dc:creator><dc:subject><rdf:Bag><rdf:li>{dni}</rdf:li></rdf:Bag>"
        '</dc:subject></rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    )


@trampa("Marcadores del índice")
def marcadores(pdf, nombre, dni):
    pdf.set_toc([[1, f"Certificado de {nombre}", 1], [2, f"DNI {dni}", 1]])


@trampa("Comentario en una anotación")
def anotaciones(pdf, nombre, dni):
    anot = pdf[0].add_text_annot((500, 60), f"Revisar el DNI {dni}")
    anot.set_info(title=nombre, subject="Revisión")
    anot.update()


@trampa("Valor de campos de formulario")
def formulario(pdf, nombre, dni):
    for n, (campo, valor) in enumerate((("nombre", nombre), ("dni", dni))):
        w = pymupdf.Widget()
        w.field_name, w.field_value = campo, valor
        w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        w.rect = pymupdf.Rect(56, 500 + 30 * n, 356, 522 + 30 * n)
        pdf[0].add_widget(w)


@trampa("Fichero adjunto")
def adjunto(pdf, nombre, dni):
    pdf.embfile_add("solicitud.txt", f"{nombre}\n{dni}\n".encode(), filename="solicitud.txt",
                    desc=f"Solicitud de {nombre}")  # fmt: skip
    for x in range(1, pdf.xref_length()):  # sin fecha de creación, para que sea reproducible
        if pdf.xref_get_key(x, "Type")[1] == "/EmbeddedFile":
            for clave in ("CreationDate", "ModDate"):
                pdf.xref_set_key(x, f"Params/{clave}", "null")


@trampa("Destino de un enlace")
def enlaces(pdf, nombre, dni):
    uri = f"https://tramites.example.org/consulta?dni={dni.replace(' ', '%20')}"
    pdf[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(56, 500, 200, 520), "uri": uri})
    return [dni]


@trampa("Texto alternativo y texto real de las etiquetas de accesibilidad")
def texto_alternativo(pdf, nombre, dni):
    raiz, elem = pdf.get_new_xref(), pdf.get_new_xref()
    pdf.update_object(raiz, f"<</Type/StructTreeRoot/K {elem} 0 R>>")
    pdf.update_object(elem, f"<</Type/StructElem/S/Figure/P {raiz} 0 R/Pg {pdf[0].xref} 0 R"
                            f"/Alt{_pdf_str(f'Firma de {nombre}')}/ActualText{_pdf_str(dni)}>>")  # fmt: skip
    pdf.xref_set_key(pdf.pdf_catalog(), "StructTreeRoot", f"{raiz} 0 R")
    pdf.xref_set_key(pdf.pdf_catalog(), "MarkInfo", "<</Marked true>>")


@trampa("JavaScript del documento")
def javascript(pdf, nombre, dni):
    js = pdf.get_new_xref()
    pdf.update_object(js, f"<</S/JavaScript/JS{_pdf_str(f'var titular = "{nombre}"; var dni = "{dni}";')}>>")
    pdf.xref_set_key(pdf.pdf_catalog(), "OpenAction", f"{js} 0 R")


@trampa("Miniatura de la página")
def miniatura(pdf, nombre, dni):
    img = _imagen_texto(f"{nombre} {dni}").convert("L")
    xref = pdf.get_new_xref()
    pdf.update_object(
        xref, f"<</Width {img.width}/Height {img.height}/ColorSpace/DeviceGray/BitsPerComponent 8>>"
    )
    pdf.update_stream(xref, img.tobytes(), new=True)
    pdf.xref_set_key(pdf[0].xref, "Thumb", f"{xref} 0 R")


# --- Trampas que se aplican sobre el fichero ya guardado


def version_anterior(pdf: pymupdf.Document, ruta, nombre: str, dni: str) -> None:
    """Guarda el dato y después lo elimina de forma incremental: sigue en la versión anterior."""
    pdf[0].insert_text(LIBRE.tl + (0, 20), f"{nombre} {dni}")
    pdf.save(ruta, no_new_id=True)
    with pymupdf.open(ruta) as d:
        d[0].add_redact_annot(LIBRE)
        d[0].apply_redactions()
        d.save(ruta, incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP, no_new_id=True)


def firma_digital(pdf: pymupdf.Document, ruta, nombre: str, dni: str) -> None:
    """Firma con un certificado autofirmado que incluye nombre y DNI. No es reproducible byte a byte."""
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sujeto = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f"{nombre} - {dni}"),
        x509.NameAttribute(NameOID.SERIAL_NUMBER, f"IDCES-{dni}"),
    ])  # fmt: skip
    ahora = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder().subject_name(sujeto).issuer_name(sujeto).public_key(clave.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(ahora - timedelta(days=1))
        .not_valid_after(ahora + timedelta(days=3650)).sign(clave, hashes.SHA256())
    )  # fmt: skip
    p12 = serialization.pkcs12.serialize_key_and_certificates(
        b"c", clave, cert, None, serialization.BestAvailableEncryption(b"x")
    )
    firmante = signers.SimpleSigner.load_pkcs12_data(p12, other_certs=[], passphrase=b"x")
    entrada = io.BytesIO(pdf.tobytes(garbage=3, no_new_id=True))
    with open(ruta, "wb") as f:
        signers.sign_pdf(IncrementalPdfFileWriter(entrada), signers.PdfSignatureMetadata(field_name="Firma"),
                         signer=firmante, output=f)  # fmt: skip


SOBRE_FICHERO = {
    "version_anterior": (version_anterior, "Versión anterior del PDF conservada por un guardado incremental"),
    "firma_digital": (firma_digital, "Certificado de la firma digital"),
}
