"""Documentos Word (#42): preparación, sustitución con el formato intacto y corpus trampa de extremo a extremo."""

import io
import re
import zipfile

import pytest
from ayuda_ldap import entrar
from ayuda_ooxml import DNI, NOMBRE, RESTOS, cambiar, docx, p, partes_de, png_con_texto, r, trampa
from django.core.files.uploadedfile import SimpleUploadedFile
from lxml import etree
from PIL import Image

from motor import word
from motor.deteccion import Deteccion
from motor.formatos import reconocer
from motor.llm import Uso
from motor.ocr import Tesseract
from trabajos import modelo, revision
from trabajos.models import Contenido, Trabajo
from trabajos.tareas import procesar

INFOTIPOS = ["PERSONA", "DNI", "EMAIL"]


@pytest.fixture
def cola(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        return [
            Deteccion(m.start(), m.end(), "PERSONA", origen="llm")
            for m in re.finditer(r"Ana Ruiz|Juan Pérez Gil", texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


def restos(datos: bytes) -> list[str]:
    """Los datos del corpus que quedan en alguna parte, en cualquier codificación."""
    encontrados = []
    for nombre, contenido in partes_de(datos).items():
        for resto in RESTOS:
            for codificado in (resto.encode(), resto.encode("utf-16-le"), resto.lower().encode()):
                if codificado in contenido or codificado in contenido.lower():
                    encontrados.append(f"{nombre}: {resto}")
    return encontrados


# --- El motor, sin la aplicación


def test_se_reconoce_por_el_contenido():
    assert reconocer(trampa(), "x.zip") == "docx"
    assert reconocer(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "cifrado.docx") == "docx"
    assert reconocer(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "antiguo.doc") is None
    hoja = io.BytesIO()
    with zipfile.ZipFile(hoja, "w") as z:
        z.writestr("[Content_Types].xml", "<Types><Override ContentType='spreadsheetml.sheet'/></Types>")
    assert reconocer(hoja.getvalue(), "hoja.docx") is None


def test_preparar_quita_lo_que_no_se_ve():
    info, preparado = word.preparar(trampa())
    assert info["avisos"] == ["cambios", "campos", "comentarios", "imagenes_quitadas", "objetos", "oculto"]
    partes = partes_de(preparado)
    assert not [n for n in partes if re.search("comments|people|customXml|docProps|embeddings|emf", n)]
    texto = word.leer(preparado)["texto"]
    for fuera in ("Nota oculta", "Oculto por estilo", "y DNI", "HYPERLINK", "mailto", "interesada"):
        assert fuera not in texto
    assert "Compareció Ana Ruiz." in texto  # lo insertado con control de cambios se queda
    assert (
        "Firma: Ana Ruiz" in texto and "Expediente de Ana Ruiz" in texto and "Según declara Ana Ruiz" in texto
    )
    assert "Fotografía de Ana Ruiz" in texto and "Datos de Ana Ruiz" in texto  # texto alternativo y título
    assert word.textos(preparado)["problemas"] == []
    ajustes = partes["word/settings.xml"].decode()
    assert "removePersonalInformation" in ajustes and "rsid" not in ajustes and "docVar" not in ajustes
    assert b"aruiz" not in b"".join(partes.values())
    assert b"rsid" not in partes["word/document.xml"]


def test_escribir_conserva_el_formato():
    cuerpo = p(
        r("D. "), r("Juan Pé", "<w:b/>"), r("rez Gil", "<w:i/>"), r(" y D. "), r("Juan Pérez Gil", "<w:u/>")
    )
    _info, preparado = word.preparar(docx(cuerpo))
    texto = word.leer(preparado)["texto"]
    tramos = [[m.start(), m.end(), "[PER]"] for m in re.finditer("Juan Pérez Gil", texto)]
    _info, resultado = word.escribir(preparado, tramos=tramos, imagenes={})
    assert word.leer(resultado)["texto"].startswith("D. [PER] y D. [PER]")
    documento = etree.fromstring(partes_de(resultado)["word/document.xml"])
    runs = [
        (
            "".join(x.itertext()),
            [etree.QName(e).localname for e in x.iter() if etree.QName(e).localname in "biu"],
        )
        for x in documento.iter(f"{{{word.W}}}r")
    ]
    assert runs == [("D. ", []), ("[PER]", ["b"]), ("", ["i"]), (" y D. ", []), ("[PER]", ["u"])]


def test_textos_encuentra_restos():
    """La verificación ve lo que quede en cualquier parte, también en los atributos."""
    cuerpo = (
        p(r("Hola"))
        + f'<w:p><w:r><w:t>x</w:t></w:r><w:r><w:rPr><w:rFonts w:ascii="{NOMBRE}"/></w:rPr></w:r></w:p>'
    )
    datos = docx(cuerpo, partes={"word/extra.xml": f"<x><y>{NOMBRE}</y></x>"})
    lugares = word.textos(datos)["lugares"]
    assert sum(NOMBRE in t for _l, t in lugares) == 2


@pytest.mark.parametrize(
    ("datos", "problema"),
    [
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100, "cifrado"),
        (b"PK\x03\x04roto", "danado"),
        (
            cambiar(
                docx(p(r("Hola"))),
                "[Content_Types].xml",
                lambda x: x.replace(
                    b"wordprocessingml.document.main+xml", b"ms-word.document.macroEnabled.main+xml"
                ),
            ),
            "macros",
        ),
        (docx(""), "vacio"),
    ],
)
def test_analizar(datos, problema):
    assert word.analizar(datos) == {"problema": problema}


def test_analizar_rechaza_dtd_y_bombas():
    xxe = docx(p(r("&x;"))).replace(
        b"<w:document", b'<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><w:document'
    )
    assert word.analizar(xxe) == {"problema": "danado"}
    bomba = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(docx(p(r("Hola"))))) as origen,
        zipfile.ZipFile(bomba, "w", zipfile.ZIP_DEFLATED) as z,
    ):
        for n in origen.namelist():
            z.writestr(n, origen.read(n))
        z.writestr("word/relleno.xml", b" " * (50 * 1024**2))
    assert word.analizar(bomba.getvalue()) == {"problema": "danado"}
    assert word.analizar(docx(p(r("Hola")))) == {"paginas": 1}


def test_campos_sin_final():
    roto = p('<w:r><w:fldChar w:fldCharType="begin"/></w:r>', r(f" MERGEFIELD {NOMBRE}"))
    assert word.analizar(docx(roto + p(r("Resto")))) == {"problema": "danado"}


# --- De extremo a extremo


def leer_imagen(datos: bytes) -> str:
    return " ".join(x.texto for x in Tesseract().leer(Image.open(io.BytesIO(datos)).convert("RGB"), ("spa",)))


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_corpus_trampa(client, cola):
    entrar(client, "usuario")
    r_ = client.post("/documento/", {"ficheros": SimpleUploadedFile("expediente.docx", trampa())})
    assert r_.status_code == 302, r_.content.decode()
    base = r_["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r_ = client.post(f"{base}datos/", {"infotipos": INFOTIPOS})
    t = Trabajo.objects.get(pk=r_["Location"].split("/")[2])
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    assert {"cambios", "comentarios", "oculto", "objetos", "imagenes_quitadas"} <= set(d.avisos)
    resultado = d.abrir(Contenido.Tipo.RESULTADO)
    assert restos(resultado) == []
    texto = word.leer(resultado)["texto"]
    assert "Expediente de [PER]" in texto and "Contacto: [EMAIL]" in texto and "DNI [DNI]" in texto
    assert "Lugar: Albacete" in texto and "Texto visible." in texto  # lo demás se conserva
    # La imagen: sin el nombre en los píxeles ni metadatos, en su formato.
    imagen = partes_de(resultado)["word/media/image1.png"]
    assert imagen.startswith(b"\x89PNG") and "Ruiz" not in leer_imagen(imagen)
    # Se descarga como Word, con su extensión.
    r_ = client.get(f"/trabajos/{t.pk}/documentos/1/")
    assert r_["Content-Type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert r_["Content-Disposition"].endswith('.docx"')
    for nombre, contenido in partes_de(resultado).items():
        if nombre.endswith((".xml", ".rels")):
            etree.fromstring(contenido)  # bien formado


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_lote_y_revision(client, cola):
    from test_api import api, crear_token

    from parametros.valores import guardar

    guardar("api", {"activa": True})
    _, valor = crear_token(client, modo="anonimizar:tokenizar", **{"datos-infotipos": INFOTIPOS})
    sencillo = docx(p(r(f"Comparece {NOMBRE}, con DNI {DNI}.")))
    con_imagen = docx(
        p(r("Firma:")) + p(word_imagen("rIdImg")),
        partes={"word/media/firma.png": png_con_texto(NOMBRE)},
        relaciones=[("rIdImg", "image", "media/firma.png")],
    )
    r_ = api(valor).post(
        "/api/v1/lotes/",
        {"ficheros": [SimpleUploadedFile("a.docx", sencillo), SimpleUploadedFile("b.docx", con_imagen)]},
    )
    assert r_.status_code == 201, r_.content
    while cola:
        procesar(cola.pop(0))
    t = Trabajo.objects.get(pk=r_.json()["id"])
    for d in t.documentos.all():
        assert d.estado == "terminado", d.error
        assert restos(d.abrir(Contenido.Tipo.RESULTADO)) == []
    assert t.documentos.get(orden=2).paginas == 2  # el documento y su imagen

    # Con revisión: lo descartado queda, lo demás no; no se vuelve a leer la imagen.
    r_ = client.post("/documento/", {"ficheros": SimpleUploadedFile("c.docx", con_imagen)})
    base = r_["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r_ = client.post(f"{base}datos/", {"infotipos": INFOTIPOS, "revisar": "on"})
    t = Trabajo.objects.get(pk=r_["Location"].split("/")[2])
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "revision", d.error
    datos = revision.detecciones(d)
    assert "imagenes" in datos["extra"] and NOMBRE in datos["texto"]
    clave = next(g.clave for g in revision.grupos(datos) if g.valor == NOMBRE)
    html = client.get(f"/trabajos/{t.pk}/revisar/").content.decode()
    assert "Una zona que hay que eliminar" not in html  # sin páginas: solo en PDF e imágenes
    client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "confirmar", f"grupo-{clave}": "ninguna"})
    procesar(cola.pop())
    d.refresh_from_db()
    assert d.estado == "terminado", d.error
    assert "Ruiz" in leer_imagen(partes_de(d.abrir(Contenido.Tipo.RESULTADO))["word/media/firma.png"])


def word_imagen(rid: str) -> str:
    from ayuda_ooxml import imagen

    return imagen(rid)
