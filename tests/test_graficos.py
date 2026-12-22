"""Firmas, logos y sellos que se ocultan (#170)."""

import base64
import io
import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageDraw
from playwright.sync_api import expect
from pyhanko.pdf_utils.generic import NumberObject
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers

from auditoria.models import Registro
from motor.deteccion import Deteccion
from motor.graficos import LOCALIZAR, huella
from motor.llm import Uso
from motor.redaccion import preparar
from parametros.models import LogoPermitido
from parametros.valores import guardar
from trabajos import modelo
from trabajos.models import Consumo, Contenido, Trabajo
from trabajos.tareas import procesar

CAJA = (300, 100, 500, 160)  # del campo de firma, en puntos PDF: origen abajo a la izquierda
FIRMANTE = "Ana Pérez - 12345678Z"
con_tesseract = pytest.mark.skipif(not shutil.which("tesseract"), reason="sin Tesseract")
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture(scope="module")
def firmante():
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sujeto = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, FIRMANTE)])
    ahora = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder().subject_name(sujeto).issuer_name(sujeto).public_key(clave.public_key())
        .serial_number(1).not_valid_before(ahora - timedelta(days=1)).not_valid_after(ahora + timedelta(days=9))
        .sign(clave, hashes.SHA256())
    )  # fmt: skip
    p12 = serialization.pkcs12.serialize_key_and_certificates(
        b"c", clave, cert, None, serialization.BestAvailableEncryption(b"x")
    )
    return signers.SimpleSigner.load_pkcs12_data(p12, other_certs=[], passphrase=b"x")


def firmado(firmante, giro=0, oculto=False) -> bytes:
    """Un PDF con un texto y una firma electrónica visible, cuyo aspecto lleva el nombre del firmante."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 100), "Contrato de arrendamiento.", fontsize=11)
    p.set_rotation(giro)
    escritor = IncrementalPdfFileWriter(io.BytesIO(doc.tobytes()))
    fields.append_signature_field(escritor, fields.SigFieldSpec("Firma", on_page=0, box=CAJA))
    if oculto:
        [campo] = escritor.root["/AcroForm"]["/Fields"]
        campo.get_object()["/F"] = NumberObject(4 | 2)
    salida = io.BytesIO()
    metadatos = signers.PdfSignatureMetadata(field_name="Firma")
    # pyHanko usa `asyncio.run`, que no admite el bucle de Playwright de las pruebas con navegador: va en otro hilo.
    with ThreadPoolExecutor(1) as hilo:
        hilo.submit(signers.sign_pdf, escritor, metadatos, signer=firmante, output=salida).result()
    return salida.getvalue()


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        return [
            Deteccion(m.start(), m.end(), "LUGAR", origen="llm") for m in re.finditer("arrendamiento", texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


def enviar(client, datos: bytes, **opciones) -> Trabajo:
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("f.pdf", datos, "application/pdf")})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:enmascarar:barra"})
    r = client.post(f"{base}datos/", {"infotipos": ["LUGAR"]} | {k: "on" for k, v in opciones.items() if v})
    return Trabajo.objects.get(pk=r["Location"].split("/")[2])


def resultado(t: Trabajo) -> tuple[str, pymupdf.Pixmap]:
    """El texto del resultado y la imagen de su página, sin girar."""
    with pymupdf.open(stream=t.documentos.get().abrir(Contenido.Tipo.RESULTADO)) as doc:
        pagina = doc[0]
        pagina.set_rotation(0)
        return pagina.get_text(), pagina.get_pixmap(dpi=72, alpha=False)


def tapada(imagen: pymupdf.Pixmap) -> bool:
    """El centro del recuadro de la firma está en negro. En la página sin girar, `y` va de arriba abajo."""
    x, y = (CAJA[0] + CAJA[2]) // 2, 842 - (CAJA[1] + CAJA[3]) // 2
    return imagen.pixel(x, y) == (0, 0, 0)


@pytest.mark.parametrize("giro", [0, 90])
def test_preparar_da_los_recuadros_de_firma_sin_girar(firmante, giro):
    info, _ = preparar(firmado(firmante, giro))
    assert info["firmado"]
    assert info["firmas"] == [[0, 300.0, 682.0, 500.0, 742.0]]


def test_un_campo_de_firma_oculto_no_cuenta(firmante):
    info, _ = preparar(firmado(firmante, oculto=True))
    assert info["firmas"] == []


@pytest.mark.parametrize("giro", [0, 90])
def test_con_la_opcion_se_tapa_la_firma(client, cola, firmante, giro):
    entrar(client, "usuario")
    t = enviar(client, firmado(firmante, giro), anonimizar_firmas=True)
    assert t.configuracion["salida"]["anonimizar_firmas"] is True
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == "terminado", d.error
    texto, imagen = resultado(t)
    assert "Contrato de" in texto and "arrendamiento" not in texto
    assert "Ana Pérez" not in texto and "signed" not in texto
    assert tapada(imagen)
    assert "graficos_ocultos" in d.avisos and "firmado" in d.avisos
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "Se han ocultado firmas, logos o sellos" in html


def test_sin_la_opcion_queda_a_la_vista(client, cola, firmante):
    entrar(client, "usuario")
    t = enviar(client, firmado(firmante))
    assert t.configuracion["salida"]["anonimizar_firmas"] is False
    procesar(cola.pop())
    t.refresh_from_db()
    texto, imagen = resultado(t)
    assert "Ana Pérez" in texto and not tapada(imagen)
    assert "graficos_ocultos" not in t.documentos.get().avisos


@pytest.mark.parametrize("ocultar", [True, False])
def test_al_revisar_se_decide_si_se_oculta(client, cola, firmante, ocultar):
    entrar(client, "usuario")
    t = enviar(client, firmado(firmante), anonimizar_firmas=True, revisar=True)
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "revision"
    html = client.get(f"/trabajos/{t.pk}/revisar/").content.decode()
    assert re.search(r'<input type="checkbox" id="grafico-0" name="grafico-0" value="1" checked>', html)
    assert "Firma en la página 1" in html
    assert "<title>Firma</title>" in html
    # Vista previa con la casilla desmarcada: la zona pasa a «se deja».
    previa = client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "previa", "grafico-presente-0": "1"})
    assert 'id="grafico-0" name="grafico-0" value="1">' in previa.content.decode()
    assert 'class="zona-queda" data-grafico="0"><title>Firma</title>' in previa.content.decode()
    datos = {"accion": "confirmar", "grafico-presente-0": "1"} | ({"grafico-0": "1"} if ocultar else {})
    client.post(f"/trabajos/{t.pk}/revisar/", datos)
    registro = Registro.objects.get(operacion="revisar_trabajo")
    assert registro.detalle["graficos_ocultos"] == int(ocultar)
    assert registro.detalle["graficos_dejados"] == int(not ocultar)
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == "terminado", d.error
    texto, imagen = resultado(t)
    assert ("Ana Pérez" in texto) is not ocultar and tapada(imagen) is ocultar
    assert ("graficos_ocultos" in d.avisos) is ocultar


def test_revision_con_navegador(web, cola, firmante, tmp_path):
    p = web
    fichero = tmp_path / "contrato.pdf"
    fichero.write_bytes(firmado(firmante))
    entrar_en(p, "usuario")
    p.ir("/documento/")
    p.get_by_label(re.compile(r"^Documento:?$")).set_input_files(fichero)
    p.get_by_role("button", name="Continuar").click()
    p.get_by_label("Indicar el tipo de dato", exact=False).first.check()
    p.get_by_role("button", name="Continuar").click()
    p.get_by_label("Anonimizar las firmas").check()
    p.get_by_label("Revisar lo detectado antes de generar el resultado").check()
    p.get_by_role("button", name="Procesar").click()
    expect(p.get_by_role("progressbar")).to_be_visible()
    procesar(cola.pop())
    p.get_by_role("link", name="Revisar lo detectado").click()
    casilla = p.get_by_label("Firma en la página 1")
    expect(casilla).to_be_checked()
    revisar(p)
    p.get_by_text("Firmas, logos y sellos (1)").click()
    casilla.uncheck()
    expect(p.locator('svg [data-grafico="0"]')).to_have_class("zona-queda")  # al momento
    p.get_by_role("button", name="Vista previa", exact=True).click()
    expect(p.get_by_label("Firma en la página 1")).not_to_be_checked()
    revisar(p)


# --- Imágenes clasificadas con el modelo con visión (fase 2)

LOGO = (60, 60, 210, 135)  # cajas de las imágenes en la página, en puntos con origen arriba a la izquierda
RUBRICA = (320, 600, 500, 680)


def imagen_logo() -> Image.Image:
    img = Image.new("RGB", (300, 150), "white")
    d = ImageDraw.Draw(img)
    d.ellipse((15, 15, 135, 135), fill="navy")
    d.rectangle((165, 45, 285, 105), fill="orange")
    return img


def imagen_rubrica() -> Image.Image:
    img = Image.new("RGB", (360, 160), "white")
    ImageDraw.Draw(img).line([(20, 120), (90, 30), (150, 130), (230, 40), (340, 110)], fill="black", width=6)
    return img


def png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def con_imagenes() -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(pymupdf.Rect(LOGO), stream=png(imagen_logo()))
    p.insert_text((72, 300), "Contrato de arrendamiento.", fontsize=11)
    p.insert_image(pymupdf.Rect(RUBRICA), stream=png(imagen_rubrica()))
    return doc.tobytes()


def clase_de(cuerpo: dict) -> str:
    """Lo que respondería el modelo: logo si hay naranja, firma si no."""
    url = cuerpo["messages"][0]["content"][1]["image_url"]["url"]
    img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")
    return "logo" if any(r > 200 and 100 < g < 200 and b < 80 for r, g, b in img.getdata()) else "firma"


@pytest.fixture
def vision(monkeypatch, settings):
    """Un modelo con visión simulado. Devuelve las clases que ha respondido, en orden."""
    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    guardar("modelo", {"vision": "vision-1", "intentos": 1})
    respuestas = []

    def transporte(peticion):
        cuerpo = json.loads(peticion.content)
        if respuestas == ["fallo"]:
            return httpx.Response(400)
        if cuerpo["messages"][0]["content"][0]["text"] == LOCALIZAR:
            respuestas.append("pagina")
            clase, caja = (
                ("firma", RUBRICA_ESCANEADA)
                if LOCALIZADA["toda"] is None
                else (clase_de(cuerpo), [20, 20, 980, 980])
            )
            contenido = json.dumps({"elementos": [{"clase": clase, "caja": caja}]})
        else:
            clase = clase_de(cuerpo)
            respuestas.append(clase)
            contenido = json.dumps({"clase": clase})
        uso = {"prompt_tokens": 500, "completion_tokens": 5}
        return httpx.Response(200, json={"choices": [{"message": {"content": contenido}}], "usage": uso})

    monkeypatch.setattr(
        modelo,
        "cliente",
        lambda espera: httpx.Client(
            base_url="http://litellm.test/v1/", transport=httpx.MockTransport(transporte)
        ),
    )
    return respuestas


def negro(imagen: pymupdf.Pixmap, caja) -> bool:
    return imagen.pixel(int((caja[0] + caja[2]) / 2), int((caja[1] + caja[3]) / 2)) == (0, 0, 0)


def procesado(client, cola, **opciones) -> tuple[Trabajo, str, pymupdf.Pixmap]:
    t = enviar(client, con_imagenes(), **opciones)
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "terminado", t.documentos.get().error
    return t, *resultado(t)


def test_se_tapan_los_logos_y_las_firmas_de_imagen(client, cola, vision):
    entrar(client, "usuario")
    t, texto, imagen = procesado(client, cola, anonimizar_firmas=True, anonimizar_logos=True)
    assert sorted(vision) == ["firma", "logo"]
    assert negro(imagen, LOGO) and negro(imagen, RUBRICA)
    assert "Contrato de" in texto
    d = t.documentos.get()
    assert "graficos_ocultos" in d.avisos and "graficos_sin_vision" not in d.avisos
    assert Consumo.objects.get(documento=d.pk).llamadas == 2


def test_solo_se_tapa_lo_elegido(client, cola, vision):
    entrar(client, "usuario")
    _t, _texto, imagen = procesado(client, cola, anonimizar_logos=True)
    assert negro(imagen, LOGO) and not negro(imagen, RUBRICA)
    _t, _texto, imagen = procesado(client, cola, anonimizar_sellos=True)
    assert not negro(imagen, LOGO) and not negro(imagen, RUBRICA)


def test_un_logo_permitido_no_se_tapa(client, cola, vision):
    LogoPermitido.objects.create(nombre="Propio", huella=huella(imagen_logo()), miniatura=b"")
    entrar(client, "usuario")
    _t, _texto, imagen = procesado(client, cola, anonimizar_firmas=True, anonimizar_logos=True)
    assert not negro(imagen, LOGO) and negro(imagen, RUBRICA)


def test_si_el_modelo_falla_se_avisa_y_se_entrega(client, cola, vision):
    vision.append("fallo")
    entrar(client, "usuario")
    t, _texto, imagen = procesado(client, cola, anonimizar_logos=True)
    assert not negro(imagen, LOGO)
    assert "graficos_fallo" in t.documentos.get().avisos


# En las imágenes de Office, el modelo responde con la imagen entera y su clase.
LOCALIZADA = {"toda": None}


@pytest.fixture
def imagenes_enteras(monkeypatch):
    monkeypatch.setitem(LOCALIZADA, "toda", True)


# La rúbrica de la página escaneada, en puntos, y lo que responde el modelo: solo su centro, en milésimas.
TRAZO = (300, 620, 480, 700)
RUBRICA_ESCANEADA = [
    (300 + 40) / 595 * 1000,
    (620 + 15) / 842 * 1000,
    (480 - 40) / 595 * 1000,
    (700 - 15) / 842 * 1000,
]


def escaneado() -> bytes:
    escala = 150 / 72
    img = Image.new("RGB", (int(595 * escala), int(842 * escala)), "white")
    d = ImageDraw.Draw(img)
    d.text((72 * escala, 100 * escala), "Contrato de arrendamiento", fill="black", font_size=int(14 * escala))
    x0, y0, x1, y1 = (v * escala for v in TRAZO)
    d.line([(x0, y1 - 10), ((x0 + x1) / 2, y0), (x1, y1 - 20), (x1, y0 + 10)], fill="black", width=6)
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_image(p.rect, stream=png(img))
    return doc.tobytes()


@con_tesseract
def test_en_una_pagina_escaneada_se_tapa_con_margen(client, cola, vision):
    guardar("lectura", {"vision": "desactivado"})
    entrar(client, "usuario")
    t = enviar(client, escaneado(), anonimizar_firmas=True)
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == "terminado", d.error
    assert vision == ["pagina"]
    _texto, imagen = resultado(t)
    x0, y0, x1, y1 = TRAZO
    # Toda la rúbrica, aunque el modelo solo diera su centro.
    for x, y in [(x0 + 2, y1 - 6), ((x0 + x1) / 2, y0 + 2), (x1 - 2, y0 + 6), (x1 - 2, y1 - 10)]:
        assert imagen.pixel(int(x), int(y)) == (0, 0, 0), (x, y)
    assert "graficos_ocultos" in d.avisos


def test_al_revisar_se_proponen_los_de_imagen(client, cola, vision):
    entrar(client, "usuario")
    t = enviar(client, con_imagenes(), anonimizar_firmas=True, anonimizar_logos=True, revisar=True)
    procesar(cola.pop())
    html = client.get(f"/trabajos/{t.pk}/revisar/").content.decode()
    assert "Logo en la página 1" in html and "Firma en la página 1" in html
    assert "Firmas, logos y sellos" in html


def test_sin_modelo_con_vision_no_se_pueden_elegir_logos_ni_sellos(client, settings):
    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    guardar("modelo", {"vision": ""})
    entrar(client, "usuario")
    r = client.post(
        "/documento/", {"ficheros": SimpleUploadedFile("f.pdf", con_imagenes(), "application/pdf")}
    )
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:enmascarar:barra"})
    html = client.get(f"{base}datos/").content.decode()
    assert re.search(r'name="anonimizar_logos"[^>]*disabled', html)
    assert re.search(r'name="anonimizar_sellos"[^>]*disabled', html)
    assert not re.search(r'name="anonimizar_firmas"[^>]*disabled', html)
    assert "no tiene configurado el modelo con visión" in html


def test_sin_modelo_con_vision_las_firmas_electronicas_si(client, cola, firmante):
    entrar(client, "usuario")
    t = enviar(client, firmado(firmante), anonimizar_firmas=True)
    procesar(cola.pop())
    t.refresh_from_db()
    assert {"graficos_ocultos", "graficos_sin_vision"} <= set(t.documentos.get().avisos)


# --- Logos permitidos


def test_logos_permitidos(client):
    entrar(client, "admin")
    assert client.get("/administracion/logos-permitidos/").status_code == 200
    fichero = SimpleUploadedFile("logo.png", png(imagen_logo()), "image/png")
    r = client.post("/administracion/logos-permitidos/", {"nombre": "  Ayuntamiento  ", "imagen": fichero})
    assert r.status_code == 302
    logo = LogoPermitido.objects.get()
    assert logo.nombre == "Ayuntamiento" and logo.huella == huella(imagen_logo())
    assert bytes(logo.miniatura).startswith(b"\x89PNG")
    html = client.get("/administracion/logos-permitidos/").content.decode()
    assert "Ayuntamiento" in html and 'src="data:image/png;base64,' in html
    assert Registro.objects.filter(
        operacion="cambiar_configuracion", detalle__parametros=["logos_permitidos"]
    )
    client.post("/administracion/logos-permitidos/", {"quitar": str(logo.pk)})
    assert not LogoPermitido.objects.exists()


@pytest.mark.parametrize(
    ("datos", "mensaje"),
    [
        ({"nombre": "", "imagen": ("a.png", b"")}, "Escribe un nombre"),
        ({"nombre": "Uno"}, "Elige una imagen"),
        ({"nombre": "Uno", "imagen": ("a.gif", b"GIF89a....")}, "No se puede leer la imagen"),
    ],
)
def test_logo_permitido_no_valido(client, datos, mensaje):
    entrar(client, "admin")
    if "imagen" in datos:
        nombre, contenido = datos["imagen"]
        datos = datos | {"imagen": SimpleUploadedFile(nombre, contenido or png(imagen_logo()), "image/png")}
    r = client.post("/administracion/logos-permitidos/", datos, follow=True)
    assert mensaje in r.content.decode() and not LogoPermitido.objects.exists()


def test_logos_permitidos_solo_administracion(client):
    entrar(client, "usuario")
    assert client.get("/administracion/logos-permitidos/").status_code == 403


def test_logos_permitidos_con_navegador(web, tmp_path):
    p = web
    fichero = tmp_path / "logo.png"
    fichero.write_bytes(png(imagen_logo()))
    entrar_en(p, "admin")
    p.ir("/administracion/logos-permitidos/")
    revisar(p)
    p.get_by_label("Nombre").fill("Ayuntamiento")
    p.get_by_label("Imagen").set_input_files(fichero)
    p.get_by_role("button", name="Añadir el logo").click()
    expect(p.get_by_text("Se ha añadido el logo.")).to_be_visible()
    revisar(p)
    p.get_by_role("button", name="Quitar Ayuntamiento").click()
    expect(p.get_by_text("No hay ningún logo permitido")).to_be_visible()


# --- Documentos de Office (fase 4)


def oscura(datos: bytes) -> bool:
    """La imagen está casi toda en negro."""
    img = Image.open(io.BytesIO(datos)).convert("L")
    return sum(img.getdata()) / (img.width * img.height) < 40


def docx_con_imagenes() -> bytes:
    from ayuda_ooxml import docx, imagen, p, r

    return docx(
        p(r("Contrato de arrendamiento."))
        + p(imagen("rIdLogo", nombre="Logo"))
        + p(imagen("rIdFirma", nombre="Firma")),
        partes={"word/media/logo.png": png(imagen_logo()), "word/media/firma.png": png(imagen_rubrica())},
        relaciones=[("rIdLogo", "image", "media/logo.png"), ("rIdFirma", "image", "media/firma.png")],
    )


def enviar_docx(client, **opciones) -> Trabajo:
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("c.docx", docx_con_imagenes())})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:enmascarar:barra"})
    r = client.post(f"{base}datos/", {"infotipos": ["LUGAR"]} | {k: "on" for k, v in opciones.items() if v})
    return Trabajo.objects.get(pk=r["Location"].split("/")[2])


@con_tesseract
@pytest.mark.usefixtures("imagenes_enteras")
def test_en_word_se_tapan_las_imagenes_elegidas(client, cola, vision):
    from ayuda_ooxml import partes_de

    guardar("lectura", {"vision": "desactivado"})
    entrar(client, "usuario")
    t = enviar_docx(client, anonimizar_logos=True)
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == "terminado", d.error
    partes = partes_de(d.abrir(Contenido.Tipo.RESULTADO))
    assert oscura(partes["word/media/logo.png"]) and not oscura(partes["word/media/firma.png"])
    assert "graficos_ocultos" in d.avisos and sorted(vision) == ["pagina", "pagina"]


@con_tesseract
@pytest.mark.usefixtures("imagenes_enteras")
def test_en_word_al_revisar(client, cola, vision):
    from ayuda_ooxml import partes_de

    guardar("lectura", {"vision": "desactivado"})
    entrar(client, "usuario")
    t = enviar_docx(client, anonimizar_logos=True, anonimizar_firmas=True, revisar=True)
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "revision"
    html = client.get(f"/trabajos/{t.pk}/revisar/").content.decode()
    # En el orden del paquete: firma.png, logo.png.
    assert "Firma en la imagen 1" in html and "Logo en la imagen 2" in html
    # Se deja el logo y se oculta la firma.
    client.post(
        f"/trabajos/{t.pk}/revisar/",
        {"accion": "confirmar", "grafico-presente-0": "1", "grafico-presente-1": "1", "grafico-0": "1"},
    )
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    partes = partes_de(d.abrir(Contenido.Tipo.RESULTADO))
    assert not oscura(partes["word/media/logo.png"]) and oscura(partes["word/media/firma.png"])
    assert len(vision) == 2  # no se vuelve a preguntar al modelo
