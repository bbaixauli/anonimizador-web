import socket
import struct
import threading

import pymupdf
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from auditoria.models import Registro
from motor.aislado import Limite, ejecutar
from parametros.valores import guardar as guardar_parametros
from trabajos import antivirus, subida
from trabajos.formularios import Ficheros
from trabajos.models import Contenido, Trabajo
from trabajos.subida import Rechazo, es_pdf, validar

pytestmark = pytest.mark.django_db
EICAR = "Win.Test.EICAR_HDB-1"


def pdf(paginas=1, texto="Hola", **guardar) -> bytes:
    doc = pymupdf.open()
    for _ in range(paginas):
        p = doc.new_page()
        if texto:
            p.insert_text((72, 72), texto)
    return doc.tobytes(**guardar)


def fichero(datos: bytes, nombre="Informe de Ana Ruiz.pdf"):
    return SimpleUploadedFile(nombre, datos, content_type="application/pdf")


def rechazo(datos, nombre="Informe de Ana Ruiz.pdf") -> Rechazo:
    with pytest.raises(Rechazo) as e:
        validar(fichero(datos, nombre))
    return e.value


# --- Proceso aislado


def ejecutar_prueba(nombre, segundos=5, **argumentos):
    return ejecutar(
        f"tests.ayuda_aislado:{nombre}", b"datos", memoria_mb=512, segundos=segundos, **argumentos
    )


def test_aislado_devuelve_el_resultado():
    assert ejecutar_prueba("eco", a=1) == {"longitud": 5, "argumentos": {"a": 1}}


@pytest.mark.parametrize(
    ("funcion", "motivo", "segundos"),
    [("memoria", "memoria", 5), ("bucle", "tiempo", 1), ("abortar", "fallo", 5)],
)
def test_aislado_limita_y_sobrevive(funcion, motivo, segundos):
    with pytest.raises(Limite) as e:
        ejecutar_prueba(funcion, segundos)
    assert e.value.motivo == motivo


def test_aislado_no_puede_escribir_ficheros(tmp_path):
    ruta = tmp_path / "copia"
    with pytest.raises(Limite):
        ejecutar_prueba("escribir", ruta=str(ruta))
    assert not ruta.exists() or ruta.stat().st_size == 0


def test_aislado_no_recibe_las_claves(monkeypatch):
    monkeypatch.setenv("CLAVES_CIFRADO", "secreta")
    variables = ejecutar_prueba("entorno")
    assert "CLAVES_CIFRADO" not in variables and "CLAVE_SECRETA" not in variables


# --- Validación


def test_la_cabecera_decide_y_no_la_extension():
    assert es_pdf(b"%PDF-1.7\n") and es_pdf(b"\n" * 100 + b"%PDF-1.4")
    assert not es_pdf(b"PK\x03\x04") and not es_pdf(b"\0" * 2000 + b"%PDF-")
    assert rechazo(b"PK\x03\x04 esto es un docx").codigo == "tipo"
    aceptado = validar(fichero(pdf(3), "sin extension"))
    assert aceptado.paginas == 3 and aceptado.nombre == "sin extension"


@pytest.mark.parametrize(
    ("datos", "codigo"),
    [
        (pdf(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b"), "cifrado"),
        (pdf(texto=""), "vacio"),
        (b"%PDF-1.7\nesto no es un PDF", "danado"),
    ],
)
def test_pdf_que_no_se_puede_tratar(datos, codigo):
    r = rechazo(datos)
    assert r.codigo == codigo and r.mensaje
    registro = Registro.objects.get()
    assert registro.operacion == "rechazar_fichero" and registro.detalle == {"motivo": codigo}
    assert "Ana" not in str(vars(registro))


def test_pdf_con_permisos_restringidos_se_acepta():
    datos = pdf(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="b", permissions=0)
    assert validar(fichero(datos)).paginas == 1


def test_limites_de_tamano_y_paginas():
    guardar_parametros("documentos", {"tamano": 1, "paginas": 2})
    assert rechazo(b"%PDF-" + b"0" * 1024**2).mensaje == "ocupa más de 1 MB."
    assert rechazo(pdf(3)).mensaje == "tiene 3 páginas y el máximo es 2. Divídelo en varios documentos."


def test_un_pdf_que_agota_los_limites_se_rechaza(monkeypatch):
    def agotar(*args, **kw):
        raise Limite("memoria")

    monkeypatch.setattr(subida, "ejecutar", agotar)
    assert rechazo(pdf()).codigo == "complejo"


def test_se_usan_los_limites_configurados(monkeypatch):
    guardar_parametros("proceso", {"memoria": 300, "tiempo": 30})
    llamadas = []
    monkeypatch.setattr(subida, "ejecutar", lambda *a, **kw: llamadas.append(kw) or {"paginas": 1})
    validar(fichero(pdf()))
    assert llamadas == [{"memoria_mb": 300, "segundos": 30}]


# --- Antivirus


@pytest.fixture
def clamd(settings):
    """Servidor que imita a clamd y responde lo que se le indique."""
    estado = {"respuesta": b"stream: OK\0", "recibido": b""}
    servidor = socket.create_server(("127.0.0.1", 0))

    def atender():
        while True:
            try:
                conexion, _ = servidor.accept()
            except OSError:
                return
            with conexion:
                assert conexion.recv(10) == b"zINSTREAM\0"
                recibido = b""
                while True:
                    (n,) = struct.unpack(">I", conexion.recv(4, socket.MSG_WAITALL))
                    if not n:
                        break
                    recibido += conexion.recv(n, socket.MSG_WAITALL)
                estado["recibido"] = recibido
                conexion.sendall(estado["respuesta"])

    threading.Thread(target=atender, daemon=True).start()
    settings.CLAMAV = f"127.0.0.1:{servidor.getsockname()[1]}"
    yield estado
    servidor.close()


def test_antivirus_limpio(clamd):
    datos = pdf(paginas=40)  # varios trozos
    assert validar(fichero(datos)).paginas == 40
    assert clamd["recibido"] == datos


def test_antivirus_detecta_una_amenaza(clamd):
    clamd["respuesta"] = f"stream: {EICAR} FOUND\0".encode()
    r = rechazo(pdf())
    assert r.codigo == "virus" and "amenaza" in r.mensaje
    assert Registro.objects.get().detalle == {"motivo": "virus", "amenaza": EICAR}


def test_sin_antivirus_disponible_no_se_acepta(clamd, settings):
    clamd["respuesta"] = b"INSTREAM size limit exceeded. ERROR\0"
    assert rechazo(pdf()).codigo == "antivirus"
    settings.CLAMAV = "127.0.0.1:1"
    assert rechazo(pdf()).codigo == "antivirus"


def test_antivirus_desactivado(settings):
    settings.CLAMAV = ""
    assert not antivirus.activo()
    assert validar(fichero(pdf())).paginas == 1


# --- Formulario y almacenamiento


def test_formulario_con_varios_ficheros():
    buenos = [fichero(pdf(), "a.pdf"), fichero(pdf(2), "b.pdf")]
    form = Ficheros(files={"ficheros": buenos})
    assert form.is_valid()
    assert [(a.nombre, a.paginas) for a in form.cleaned_data["ficheros"]] == [("a.pdf", 1), ("b.pdf", 2)]

    form = Ficheros(files={"ficheros": [fichero(pdf(), "a.pdf"), fichero(b"hola", "falso.pdf")]})
    assert not form.is_valid()
    assert form.errors["ficheros"] == [
        "«falso.pdf» no tiene un formato admitido. Se admiten PDF, Word (DOCX), PowerPoint (PPTX), Excel (XLSX), TXT, CSV, Markdown, JPG, PNG y TIFF, comprobados por su contenido; los de texto, en UTF-8, UTF-16 o Windows-1252."
    ]
    assert Ficheros(files={}).errors["ficheros"] == ["Elige al menos un documento."]


def test_formulario_respeta_el_maximo_por_lote():
    guardar_parametros("documentos", {"ficheros": 2})
    form = Ficheros(files={"ficheros": [fichero(pdf())]}, ya=2)
    assert form.errors["ficheros"] == ["Se admiten 2 documentos por trabajo."]


def test_guardar_cifra_nombre_y_contenido(django_user_model):
    t = Trabajo.objects.create(propietario=django_user_model.objects.create(username="ana"), tipo="documento")
    datos = pdf(texto="Ana Ruiz")
    docs = subida.guardar(t, [validar(fichero(datos))])
    assert docs[0].abrir(Contenido.Tipo.NOMBRE) == b"Informe de Ana Ruiz.pdf"
    assert docs[0].abrir(Contenido.Tipo.ORIGINAL) == datos
    for c in Contenido.objects.all():
        assert b"Ana Ruiz" not in bytes(c.datos) and b"%PDF" not in bytes(c.datos)


def test_aislado_devuelve_un_fichero():
    informe, datos = ejecutar("tests.ayuda_aislado:fichero", b"abc\0", memoria_mb=512, segundos=5)
    assert informe == {"tamano": 4} and datos == b"\0cba"
