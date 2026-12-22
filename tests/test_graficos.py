"""Firmas, logos y sellos que se ocultan (#170)."""

import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.core.files.uploadedfile import SimpleUploadedFile
from playwright.sync_api import expect
from pyhanko.pdf_utils.generic import NumberObject
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers

from auditoria.models import Registro
from motor.deteccion import Deteccion
from motor.llm import Uso
from motor.redaccion import preparar
from trabajos import modelo
from trabajos.models import Contenido, Trabajo
from trabajos.tareas import procesar

CAJA = (300, 100, 500, 160)  # del campo de firma, en puntos PDF: origen abajo a la izquierda
FIRMANTE = "Ana Pérez - 12345678Z"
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
    assert "Se han ocultado firmas del documento" in html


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
    assert 'class="zona-queda"><title>Firma</title>' in previa.content.decode()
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
    casilla.uncheck()
    p.get_by_role("button", name="Vista previa", exact=True).click()
    expect(p.get_by_label("Firma en la página 1")).not_to_be_checked()
    revisar(p)
