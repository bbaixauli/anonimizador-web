import re

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.core.files.uploadedfile import SimpleUploadedFile
from playwright.sync_api import expect

from motor.deteccion import Deteccion
from motor.llm import Uso
from parametros.valores import guardar
from trabajos import modelo
from trabajos.errores import ErrorProceso
from trabajos.models import Contenido, Documento, Trabajo
from trabajos.procesadores import PROCESADORES
from trabajos.tareas import procesar, recuperar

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
            Deteccion(m.start(), m.end(), "PERSONA", origen="llm")
            for m in re.finditer("Juan Pérez Gil", texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)


def pdf(texto="Comparece D. Juan Pérez Gil.") -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), texto, fontsize=11)
    return doc.tobytes()


def ficheros(n, desde=1):
    return [SimpleUploadedFile(f"f{i}.pdf", pdf(), "application/pdf") for i in range(desde, desde + n)]


def lote(client, n=3, modo="anonimizar:tokenizar", **datos) -> Trabajo:
    r = client.post("/lote/", {"ficheros": ficheros(n)})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": modo})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA"]} | datos)
    return Trabajo.objects.get(pk=r["Location"].split("/")[2])


def vaciar_cola(cola):
    while cola:
        procesar(cola.pop(0))


def test_subir_en_varias_veces_y_quitar(client):
    entrar(client, "usuario")
    r = client.post("/lote/", {"ficheros": ficheros(2), "anadir": "1"})
    base = r["Location"].removesuffix("fichero/")
    assert r["Location"].endswith("/fichero/")
    client.post(f"{base}fichero/", {"ficheros": ficheros(1, desde=3), "anadir": "1"})
    html = client.get(f"{base}fichero/").content.decode()
    assert "3 documentos subidos" in html and "<li>f3.pdf</li>" in html
    t = Trabajo.objects.get()
    assert list(t.documentos.values_list("orden", flat=True)) == [1, 2, 3]
    client.post(f"{base}fichero/", {"vaciar": "1"})
    assert not t.documentos.exists()
    assert client.post(f"{base}fichero/", {}).status_code == 200  # sin documentos no se sigue


def test_el_maximo_por_lote_es_configurable(client):
    guardar("documentos", {"ficheros": 2})
    entrar(client, "usuario")
    r = client.post("/lote/", {"ficheros": ficheros(3)})
    assert "Se admiten 2 documentos por trabajo." in r.content.decode()


def test_un_documento_erroneo_no_detiene_el_resto(client, cola, monkeypatch):
    real = PROCESADORES["lote"]

    def fallar_el_segundo(documento, avanzar):
        if documento.orden == 2:
            raise ErrorProceso("documento_complejo")
        return real(documento, avanzar)

    monkeypatch.setitem(PROCESADORES, "lote", fallar_el_segundo)
    entrar(client, "usuario")
    t = lote(client)
    vaciar_cola(cola)
    t.refresh_from_db()
    assert t.estado == "parcial"
    assert list(t.documentos.values_list("estado", flat=True)) == ["terminado", "fallido", "terminado"]
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "Descargar el documento 3" in html and "dividirlo en partes" in html
    r = client.get(f"/trabajos/{t.pk}/documentos/3/")
    assert r["Content-Disposition"].endswith('"documento-003-anonimizado.pdf"')
    assert "Juan" not in " ".join(p.get_text() for p in pymupdf.open(stream=r.content))
    # Volver a procesar el que ha fallado: hay que elegirlo de nuevo.
    assert "la posición 2" in client.get(f"/trabajos/{t.pk}/repetir/").content.decode()
    monkeypatch.setitem(PROCESADORES, "lote", real)
    r = client.post(f"/trabajos/{t.pk}/repetir/", {"ficheros": ficheros(1)})
    nuevo = Trabajo.objects.exclude(pk=t.pk).get()
    assert r["Location"] == f"/trabajos/{nuevo.pk}/" and nuevo.estado == "en_cola"
    assert {k: v for k, v in nuevo.configuracion.items() if k in ("procedimiento", "modo", "salida")} == {
        k: v for k, v in t.configuracion.items() if k in ("procedimiento", "modo", "salida")
    }
    vaciar_cola(cola)
    nuevo.refresh_from_db()
    assert nuevo.estado == "terminado"


def test_un_lote_grande_no_bloquea_a_los_demas(client, cola, settings):
    settings.LOTE_EN_PARALELO = 2
    entrar(client, "usuario")
    t = lote(client, n=5)
    assert len(cola) == 2  # el resto espera su turno
    client.post("/salir/")
    entrar(client, "gestor")
    r = client.post("/documento/", {"ficheros": ficheros(1)})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    client.post(f"{base}datos/", {"infotipos": ["PERSONA"]})
    individual = Documento.objects.get(trabajo__tipo="documento").pk
    assert len(cola) == 3 and str(individual) == cola[-1]  # entra en la cola sin esperar al lote
    procesar(cola.pop(0))  # termina uno del lote: entra el siguiente
    assert len(cola) == 3
    vaciar_cola(cola)
    t.refresh_from_db()
    assert t.estado == "terminado" and t.documentos.filter(estado="terminado").count() == 5


def test_recuperar_reanuda_un_lote_detenido(client, cola, settings):
    settings.LOTE_EN_PARALELO = 1
    entrar(client, "usuario")
    t = lote(client, n=2)
    cola.clear()  # se pierde el mensaje
    Documento.objects.filter(trabajo=t, orden=1).update(estado="terminado")
    recuperar()
    assert cola == [str(t.documentos.get(orden=2).pk)]


@pytest.mark.parametrize("coherente", [True, False])
def test_seudonimos_coherentes_en_el_lote(client, cola, coherente):
    entrar(client, "usuario")
    t = lote(client, n=2, modo="pseudonimizar:tokenizar", **({"coherente": "on"} if coherente else {}))
    assert t.configuracion["coherente"] is coherente
    vaciar_cola(cola)
    textos = [
        pymupdf.open(stream=d.abrir(Contenido.Tipo.RESULTADO))[0].get_text() for d in t.documentos.all()
    ]
    tokens = [re.search(r"\[PER_\d+\]", x)[0] for x in textos]
    assert (tokens[0] == tokens[1]) is coherente


def test_anonimizar_no_pregunta_por_la_coherencia(client):
    entrar(client, "usuario")
    r = client.post("/lote/", {"ficheros": ficheros(1)})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    assert "mismo seudónimo" not in client.get(f"{base}datos/").content.decode()
    client.post(f"{base}modo/", {"modo": "pseudonimizar:tokenizar"})
    assert "mismo seudónimo" in client.get(f"{base}datos/").content.decode()


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, cola, ancho, tmp_path):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})

    def comprobar():
        revisar(p)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    rutas = []
    for i in range(3):
        rutas.append(tmp_path / f"f{i}.pdf")
        rutas[-1].write_bytes(pdf())
    titulo = p.get_by_role("heading", level=1)
    entrar_en(p, "usuario")
    menu(p, "Anonimizar", "Anonimizar o pseudonimizar varios documentos a la vez")
    expect(titulo).to_have_text("Documentos")
    comprobar()
    p.get_by_label(re.compile(r"^Documentos:?$")).set_input_files(rutas[:2])
    p.get_by_role("button", name="Subir y elegir más").click()
    expect(p.get_by_role("heading", name="2 documentos subidos")).to_be_visible()
    comprobar()
    p.get_by_label(re.compile(r"^Documentos:?$")).set_input_files(rutas[2:])
    p.get_by_role("button", name="Continuar").click()
    expect(titulo).to_have_text("Cómo ocultar los datos")
    p.get_by_label("Indicar el tipo de dato", exact=False).first.check()
    p.get_by_role("button", name="Continuar").click()
    expect(titulo).to_have_text("Qué datos ocultar")
    p.get_by_role("button", name="Procesar").click()
    expect(p.get_by_role("table", name="Documentos del lote")).to_be_visible()
    comprobar()
    vaciar_cola(cola)
    expect(p.get_by_role("link", name="Descargar el documento 3")).to_be_visible()
    expect(p.locator("#anuncios")).to_have_text("Terminado")
    comprobar()
