"""Presentaciones PowerPoint (#44): preparación, recortes, gráficos y corpus trampa de extremo a extremo."""

import io
import re

import pytest
from ayuda_ldap import entrar
from ayuda_ooxml import DNI, NOMBRE, RESTOS, ap, ar, caja, cambiar, diapositiva, partes_de, pptx, trampa_pptx
from django.core.files.uploadedfile import SimpleUploadedFile
from lxml import etree
from PIL import Image

from motor import powerpoint
from motor.deteccion import Deteccion
from motor.formatos import reconocer
from motor.llm import Uso
from motor.ocr import Tesseract
from trabajos import modelo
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
    encontrados = []
    for nombre, contenido in partes_de(datos).items():
        for resto in RESTOS:
            for codificado in (resto.encode(), resto.encode("utf-16-le"), resto.lower().encode()):
                if codificado in contenido or codificado in contenido.lower():
                    encontrados.append(f"{nombre}: {resto}")
    return encontrados


def leer_imagen(datos: bytes) -> str:
    return " ".join(x.texto for x in Tesseract().leer(Image.open(io.BytesIO(datos)).convert("RGB"), ("spa",)))


def test_se_reconoce_por_el_contenido():
    assert reconocer(trampa_pptx(), "x.zip") == "pptx"
    assert reconocer(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "cifrada.pptx") == "pptx"


def test_preparar():
    info, preparado = powerpoint.preparar(trampa_pptx())
    assert info["avisos"] == ["comentarios", "diapositivas_ocultas", "objetos", "recortes"]
    partes = partes_de(preparado)
    assert not [n for n in partes if re.search("comment|tags|embeddings|docProps|slide2", n)]
    assert b'sldId id="257"' not in partes["ppt/presentation.xml"]  # la oculta ya no está en la lista
    texto = powerpoint.leer(preparado)["texto"]
    assert "Borrador" not in texto and "Vídeo" not in texto and "Revisar el DNI" not in texto
    for visible in (
        "Recordar llamar a Ana Ruiz",
        "Pagos a Ana Ruiz",
        "Preparado por Ana Ruiz",
        "Caso Ana Ruiz",
    ):
        assert visible in texto  # notas, gráfico, patrón y nombre de la diapositiva
    assert powerpoint.textos(preparado)["problemas"] == []


def test_un_recorte_quita_lo_que_no_se_ve():
    _info, preparado = powerpoint.preparar(trampa_pptx())
    (nombre,) = powerpoint.leer(preparado)["imagenes"]
    recortada = partes_de(preparado)[nombre]
    assert Image.open(io.BytesIO(recortada)).size == (900, 160)
    assert "Sin datos" in leer_imagen(recortada) and "Ruiz" not in leer_imagen(recortada)
    assert b'r="50000"' not in partes_de(preparado)["ppt/slides/slide1.xml"]


def test_rechazos():
    datos = pptx([(diapositiva(caja(2, ap(ar("Hola")))), [])])
    con_macros = cambiar(
        datos,
        "[Content_Types].xml",
        lambda x: x.replace(
            b"presentationml.presentation.main+xml", b"ms-powerpoint.presentation.macroEnabled.main+xml"
        ),
    )
    assert powerpoint.analizar(con_macros) == {"problema": "macros"}
    assert powerpoint.analizar(datos) == {"paginas": 1}
    assert powerpoint.analizar(pptx([(diapositiva(), [])])) == {"problema": "vacio"}


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_corpus_trampa(client, cola):
    entrar(client, "usuario")
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("presentacion.pptx", trampa_pptx())})
    assert r.status_code == 302, r.content.decode()
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": INFOTIPOS})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    resultado = d.abrir(Contenido.Tipo.RESULTADO)
    assert restos(resultado) == []
    texto = powerpoint.leer(resultado)["texto"]
    assert "Recordar llamar a [PER]" in texto and "DNI [DNI]" in texto and "Contacto: [EMAIL]" in texto
    assert "Interesada" in texto and "Sin datos" in leer_imagen(
        partes_de(resultado)["ppt/media/image1-recorte1.png"]
    )
    # Los fragmentos se conservan, con su formato: el sustituto va en el primero que ocupaba el dato.
    diapositiva_ = etree.fromstring(partes_de(resultado)["ppt/slides/slide1.xml"])
    parrafo = next(diapositiva_.iter("{*}p"))
    fragmentos = [
        (e.findtext("{*}t"), e.find("{*}rPr").get("b"), e.find("{*}rPr").get("i"))
        for e in parrafo.iter("{*}r")
    ]
    assert fragmentos == [
        ("[PER]", None, None),
        ("", "1", None),
        ("", None, "1"),
        (", DNI [DNI]", None, None),
    ]
    r = client.get(f"/trabajos/{t.pk}/documentos/1/")
    assert r["Content-Type"] == "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    assert r["Content-Disposition"].endswith('.pptx"')
    for nombre, contenido in partes_de(resultado).items():
        if nombre.endswith((".xml", ".rels")):
            etree.fromstring(contenido)
    assert NOMBRE not in str(d.resumen) and DNI not in str(d.avisos)
