import csv
import io
import re
import zipfile

import pymupdf
import pytest
from ayuda_ldap import entrar
from django.core.files.uploadedfile import SimpleUploadedFile

from auditoria.models import Registro
from motor.deteccion import Deteccion
from motor.llm import Uso
from trabajos import modelo
from trabajos.documentos import procesar_documento
from trabajos.errores import ErrorProceso
from trabajos.models import Trabajo
from trabajos.procesadores import PROCESADORES
from trabajos.tareas import procesar

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        return [
            Deteccion(m.start(), m.end(), "PERSONA", origen="llm") for m in re.finditer("Ana Ruiz", texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)


def pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Comparece Ana Ruiz.", fontsize=11)
    return doc.tobytes()


def lote(client, cola, monkeypatch, modo="anonimizar:tokenizar", fallar=(2,)) -> Trabajo:
    def procesador(documento, avanzar):
        if documento.orden in fallar:
            raise ErrorProceso("documento_complejo")
        return procesar_documento(documento, avanzar)

    monkeypatch.setitem(PROCESADORES, "lote", procesador)
    nombres = ["expediente-ana-ruiz.pdf", "otro.pdf", "expediente-ana-ruiz (2).pdf"]
    r = client.post(
        "/lote/", {"ficheros": [SimpleUploadedFile(n, pdf(), "application/pdf") for n in nombres]}
    )
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": modo})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA"], "coherente": "on"})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    while cola:
        procesar(cola.pop(0))
    t.refresh_from_db()
    return t


def descargar(client, t) -> zipfile.ZipFile:
    r = client.get(f"/trabajos/{t.pk}/zip/")
    assert r.status_code == 200 and r["Content-Type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content)))


def test_zip_con_los_verificados_y_el_informe(client, cola, monkeypatch):
    entrar(client, "usuario")
    t = lote(client, cola, monkeypatch)
    assert t.estado == "parcial"
    Registro.objects.all().delete()
    z = descargar(client, t)
    assert z.namelist() == ["informe.csv", "documento-001-anonimizado.pdf", "documento-003-anonimizado.pdf"]
    for nombre in z.namelist()[1:]:
        texto = pymupdf.open(stream=z.read(nombre))[0].get_text()
        assert "Ana" not in texto and "[PER]" in texto
    filas = list(csv.reader(io.StringIO(z.read("informe.csv").decode("utf-8-sig")), delimiter=";"))
    assert [f[:3] for f in filas] == [
        ["Posición", "Estado", "Fichero en el ZIP"],
        ["1", "Terminado", "documento-001-anonimizado.pdf"],
        ["2", "Fallido", ""],
        ["3", "Terminado", "documento-003-anonimizado.pdf"],
    ]
    assert "Nombres y apellidos: 1" in filas[1][3] and "dividirlo en partes" in filas[2][4]
    todo = b"".join(z.read(n) for n in z.namelist())
    assert b"expediente" not in todo and b"Ana Ruiz" not in z.read("informe.csv")
    [r] = Registro.objects.all()
    assert (r.operacion, r.detalle) == ("descargar_resultado", {"tipo": "lote", "documentos": 2})


def test_sin_correspondencias(client, cola, monkeypatch):
    entrar(client, "gestor")
    t = lote(client, cola, monkeypatch, modo="pseudonimizar:tokenizar", fallar=())
    z = descargar(client, t)
    assert z.namelist() == ["informe.csv", *(f"documento-00{i}-pseudonimizado.pdf" for i in (1, 2, 3))]
    assert b"Ana Ruiz" not in b"".join(z.read(n) for n in z.namelist())
    assert "attachment" in client.get(f"/trabajos/{t.pk}/correspondencias/")["Content-Disposition"]  # aparte


def test_solo_lotes_terminados_y_propios(client, cola, monkeypatch):
    entrar(client, "usuario")
    t = lote(client, cola, monkeypatch, fallar=(1, 2, 3))
    assert t.estado == "fallido"
    assert client.get(f"/trabajos/{t.pk}/zip/").status_code == 404  # ninguno verificado
    t = lote(client, cola, monkeypatch, fallar=())
    Trabajo.objects.filter(pk=t.pk).update(estado="en_proceso")
    assert client.get(f"/trabajos/{t.pk}/zip/").status_code == 404
    Trabajo.objects.filter(pk=t.pk).update(estado="terminado")
    assert "Descargar los 3 documentos procesados (ZIP)" in client.get(f"/trabajos/{t.pk}/").content.decode()
    client.post("/salir/")
    entrar(client, "gestor")
    assert client.get(f"/trabajos/{t.pk}/zip/").status_code == 404
