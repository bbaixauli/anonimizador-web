"""TXT, CSV, Markdown, JPG, PNG y TIFF: reconocimiento, codificación y corpus trampa de extremo a extremo."""

import csv
import io
import re
import zipfile

import pymupdf
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, PngImagePlugin

from motor import imagenes
from motor.deteccion import Deteccion
from motor.formatos import NoEsTexto, codificar, decodificar, reconocer
from motor.limpieza import nombre_de_salida
from motor.llm import Uso
from motor.ocr import Tesseract
from motor.rasterizar import rasterizar
from parametros.valores import guardar
from trabajos import modelo
from trabajos.models import Trabajo
from trabajos.tareas import procesar

NOMBRE = "Ana Ruiz Gómez"
DNI = "12345678Z"


# --- Reconocimiento y codificación


def png_vacio(**kw) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(b, "PNG", **kw)
    return b.getvalue()


def test_se_reconoce_por_el_contenido():
    assert reconocer(b"%PDF-1.7\n...", "x.txt") == "pdf"
    assert reconocer(png_vacio(), "foto.txt") == "png"
    assert reconocer(b"\xff\xd8\xff\xe0", "a") == "jpeg"
    assert reconocer(b"II*\x00....", "a.tif") == "tiff" and reconocer(b"MM\x00*", "a") == "tiff"
    assert reconocer("Hola, señor".encode(), "nota.TXT") == "txt"
    assert reconocer(b"a;b\n1;2\n", "datos.csv") == "csv"
    assert reconocer(b"# Titulo\n", "leeme.markdown") == "md"
    # Lo que no se reconoce por el contenido, ni es texto con una extensión de texto, no se admite.
    assert reconocer(b"PK\x03\x04", "hoja.csv") is None
    assert reconocer(b"\x00\x01\x02binario", "x.txt") is None
    assert reconocer(b"hola", "x.docx") is None and reconocer(b"hola", "sin-extension") is None


@pytest.mark.parametrize(
    ("datos", "codificacion"),
    [
        ("Señora Núñez".encode(), "utf-8"),
        ("﻿Señora".encode(), "utf-8-sig"),
        ("Señora".encode("utf-16"), "utf-16"),
        ("Señora Núñez, €".encode("cp1252"), "cp1252"),
    ],
)
def test_codificaciones(datos, codificacion):
    texto, c = decodificar(datos)
    assert c == codificacion and texto.startswith("Señora")
    assert codificar(texto, c)[0] == datos


def test_no_es_texto_si_tiene_controles():
    with pytest.raises(NoEsTexto):
        decodificar(b"hola\x00mundo")


def test_si_el_sustituto_no_cabe_se_usa_utf8():
    assert codificar("Señora 😀", "cp1252") == ("Señora 😀".encode("utf-8-sig"), "utf-8-sig")


def test_nombre_de_salida_con_extension():
    assert nombre_de_salida(3, "anonimizar", "csv") == "documento-003-anonimizado.csv"


# --- Imágenes


def imagen_con_texto(lineas, formato="PNG", **kw) -> bytes:
    """Una página escaneada: el texto se dibuja con PyMuPDF para que el OCR lo lea bien."""
    doc = pymupdf.open()
    pagina = doc.new_page(width=420, height=60 + 30 * len(lineas))
    for i, linea in enumerate(lineas):
        pagina.insert_text((30, 45 + 30 * i), linea, fontsize=16)
    pix = pagina.get_pixmap(dpi=200)
    imagen = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    b = io.BytesIO()
    imagen.save(b, formato, **kw)
    return b.getvalue()


def test_analizar_imagenes():
    assert imagenes.analizar(png_vacio()) == {"paginas": 1}
    assert imagenes.analizar(b"\x89PNG\r\n\x1a\nroto")["problema"] == "danado"
    b = io.BytesIO()
    Image.new("1", (10_000, 7_000)).save(b, "PNG")  # 70 Mpx, aunque ocupe poco
    assert imagenes.analizar(b.getvalue())["problema"] == "complejo"


def test_ida_y_vuelta_sin_metadatos():
    exif = Image.Exif()
    exif[0x010E] = NOMBRE  # ImageDescription
    exif[0x013B] = NOMBRE  # Artist
    datos = imagen_con_texto(["Hola"], "JPEG", exif=exif, comment=NOMBRE.encode())
    assert "exif" in imagenes.metadatos(datos)["restos"]
    _info, pdf = imagenes.a_pdf(datos)
    _raster, rasterizado = rasterizar(pdf, capa_texto=False)
    for formato in ("jpeg", "png", "tiff"):
        _i, salida = imagenes.de_pdf(rasterizado, formato=formato)
        assert imagenes.metadatos(salida)["restos"] == [], formato
        assert NOMBRE.encode() not in salida and b"Ana" not in salida
        assert Image.open(io.BytesIO(salida)).size == Image.open(io.BytesIO(datos)).size


# --- Corpus trampa de extremo a extremo, por la API


@pytest.fixture
def cola(monkeypatch, settings):
    guardar("api", {"activa": True})

    def detectar(texto, configuracion, infotipos, avanzar):
        encontrados = [
            Deteccion(m.start(), m.end(), "PERSONA", origen="llm") for m in re.finditer(NOMBRE, texto)
        ]
        return encontrados, Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


def tiff_de_dos_paginas() -> bytes:
    paginas = [
        Image.open(io.BytesIO(imagen_con_texto(["Primera hoja sin datos"]))),
        Image.open(io.BytesIO(imagen_con_texto([f"Comparece {NOMBRE}", f"con DNI {DNI}"]))),
    ]
    b = io.BytesIO()
    paginas[0].save(b, "TIFF", save_all=True, append_images=paginas[1:], description=NOMBRE)
    return b.getvalue()


def png_con_texto_oculto() -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", NOMBRE)
    info.add_itxt("Description", f"{NOMBRE} {DNI}")
    return imagen_con_texto([f"Firmado: {NOMBRE}"], "PNG", pnginfo=info)


TRAMPAS = {
    "acta.txt": (f"Comparece D.ª {NOMBRE}, con DNI {DNI}.\r\nSe acuerda archivar.\r\n").encode("cp1252"),
    "unicode.txt": f"Nota para {NOMBRE} — DNI {DNI} 😀".encode("utf-16"),
    "personas.csv": (
        "id;nombre;observaciones\r\n"
        f'1;{NOMBRE};"Llamar; dice {NOMBRE}\r\nen dos líneas"\r\n'
        f"2;Otra persona;DNI {DNI}\r\n"
    ).encode("cp1252"),
    "notas.md": f"# Expediente\n\n- Interesada: **{NOMBRE}**\n- [{NOMBRE}](mailto:x@ejemplo.test)\n\n```\n{DNI}\n```\n".encode(),
    "escaneo.png": png_con_texto_oculto(),
    "foto.jpg": imagen_con_texto([f"Comparece {NOMBRE}", f"DNI {DNI}"], "JPEG", comment=NOMBRE.encode()),
    "hojas.tif": tiff_de_dos_paginas(),
}


def leer_imagen(datos: bytes) -> str:
    texto = []
    for pagina in imagenes._paginas(datos):
        b = io.BytesIO()
        pagina.convert("RGB").save(b, "PNG")
        texto.append(" ".join(p.texto for p in Tesseract().leer(Image.open(b), ("spa",))))
    return " ".join(texto)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_corpus_trampa(client, cola):
    from test_api import api, crear_token

    _, valor = crear_token(client, modo="anonimizar:tokenizar", **{"datos-infotipos": ["PERSONA", "DNI"]})
    ficheros = [SimpleUploadedFile(n, d) for n, d in TRAMPAS.items()]
    r = api(valor).post("/api/v1/lotes/", {"ficheros": ficheros})
    assert r.status_code == 201, r.content
    while cola:
        procesar(cola.pop(0))
    t = Trabajo.objects.get(pk=r.json()["id"])
    estados = {d.orden: (d.estado, d.error) for d in t.documentos.all()}
    assert all(e == ("terminado", "") for e in estados.values()), estados
    z = zipfile.ZipFile(io.BytesIO(b"".join(api(valor).get(f"/api/v1/lotes/{t.pk}/zip/").streaming_content)))
    salida = {n.split("-")[1]: z.read(n) for n in z.namelist() if n.startswith("documento-")}
    assert sorted(n.rsplit(".", 1)[1] for n in z.namelist() if n.startswith("documento-")) == sorted(
        ["txt", "txt", "csv", "md", "png", "jpg", "tif"]
    )
    acta, unicode_, personas, notas, escaneo, foto, hojas = (salida[f"{i:03d}"] for i in range(1, 8))

    # Textos: en su codificación, sin los datos y con el resto intacto.
    assert acta.decode("cp1252").endswith("[PER], con DNI [DNI].\r\nSe acuerda archivar.\r\n")
    assert unicode_.startswith(b"\xff\xfe") and NOMBRE not in unicode_.decode("utf-16")
    assert (
        notas.decode().startswith("# Expediente")
        and NOMBRE not in notas.decode()
        and DNI not in notas.decode()
    )

    # CSV: mismas filas y columnas, el mismo separador, y la celda con separador y salto de línea sigue entera.
    filas = list(csv.reader(io.StringIO(personas.decode("cp1252"), newline=""), delimiter=";"))
    assert [len(f) for f in filas] == [3, 3, 3]
    assert filas[1][1] == "[PER]" and filas[1][2] == "Llamar; dice [PER]\r\nen dos líneas"
    assert filas[2] == ["2", "Otra persona", "DNI [DNI]"]

    # Imágenes: ni en los píxeles ni en los metadatos.
    for nombre, datos in (("png", escaneo), ("jpg", foto), ("tif", hojas)):
        assert imagenes.metadatos(datos)["restos"] == [], nombre
        assert NOMBRE.encode() not in datos and NOMBRE.encode("utf-16-le") not in datos, nombre
        leido = leer_imagen(datos)
        assert "Ruiz" not in leido and DNI not in leido.replace(" ", ""), (nombre, leido)
    assert Image.open(io.BytesIO(hojas)).n_frames == 2
    assert "Primera" in leer_imagen(hojas)  # lo que no es un dato se conserva
    assert t.documentos.get(orden=5).resumen.get("PERSONA", 0) >= 1  # el OCR sí lo había leído en el original


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_rechazos(client, cola):
    from test_api import api, crear_token

    guardar("documentos", {"caracteres": 1000})
    _, valor = crear_token(client)
    for nombre, datos, motivo in (
        ("binario.txt", b"\x00\x01\x02", "tipo"),
        ("largo.txt", b"a" * 1001, "caracteres"),
        ("vacio.csv", b"   \n", "vacio"),
        ("hoja.xlsx", b"PK\x03\x04", "tipo"),
    ):
        r = api(valor).post("/api/v1/lotes/", {"ficheros": [SimpleUploadedFile(nombre, datos)]})
        assert r.json()["error"]["documentos"][0]["motivo"] == motivo, nombre
    # Lo que solo se descubre al analizar el fichero rechaza el lote después de crearlo.
    r = api(valor).post(
        "/api/v1/lotes/", {"ficheros": [SimpleUploadedFile("roto.png", b"\x89PNG\r\n\x1a\nroto")]}
    )
    lote = api(valor).get(r["Location"]).json()
    assert lote["estado"] == "rechazado" and lote["documentos"][0]["error"]["codigo"] == "danado"
