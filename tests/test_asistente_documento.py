import logging
import re

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from django.core.files.uploadedfile import SimpleUploadedFile
from playwright.sync_api import expect

from auditoria.models import Registro
from motor.aislado import Limite
from motor.deteccion import Deteccion
from motor.llm import Uso
from parametros.valores import guardar
from trabajos import documentos, modelo
from trabajos.models import Contenido, Trabajo
from trabajos.tareas import procesar

LINEAS = ["D. Juan Pérez Gil, con DNI 99000001H.", "Lugar: Albacete, junto a Ana Ruiz."]
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        valores = {"PERSONA": "D. Juan Pérez Gil|Ana Ruiz", "LUGAR": "Albacete"}
        return [
            Deteccion(m.start(), m.end(), i, origen="llm")
            for i, patron in valores.items()
            if i in infotipos
            for m in re.finditer(patron, texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)


def pdf(lineas=LINEAS) -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    for i, linea in enumerate(lineas):
        p.insert_text((72, 100 + 20 * i), linea, fontsize=11)
    return doc.tobytes()


def subir(client, nombre="expediente.pdf", datos=None, url="/documento/"):
    return client.post(url, {"ficheros": SimpleUploadedFile(nombre, datos or pdf(), "application/pdf")})


def rellenar(client, modo="anonimizar:tokenizar", infotipos=("PERSONA", "DNI", "LUGAR"), **salida):
    r = subir(client)
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": modo})
    r = client.post(f"{base}datos/", {"infotipos": infotipos} | {k: "on" for k, v in salida.items() if v})
    return Trabajo.objects.get(pk=r["Location"].split("/")[2])


def texto(datos: bytes) -> str:
    with pymupdf.open(stream=datos) as doc:
        return " ".join(p.get_text(sort=True) for p in doc)


def test_anonimizar_un_pdf(client, cola):
    entrar(client, "usuario")
    Registro.objects.all().delete()
    t = rellenar(client)
    assert t.estado == "en_cola" and t.tipo == "documento"
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == "terminado" and d.resumen == {"PERSONA": 2, "DNI": 1, "LUGAR": 1}
    assert set(Contenido.objects.values_list("tipo", flat=True)) == {"nombre", "resultado"}
    r = client.get(f"/trabajos/{t.pk}/documentos/1/")
    assert r["Content-Type"] == "application/pdf"
    assert r["Content-Disposition"] == 'attachment; filename="documento-001-anonimizado.pdf"'
    resultado = texto(r.content)
    palabras = re.sub(r"\s+([,.])", r"\1", resultado).split()  # el sustituto deja hueco hasta el signo
    assert palabras[:5] == ["[PER],", "con", "DNI", "[DNI].", "Lugar:"], palabras
    assert palabras[5:] == ["[LUG],", "junto", "a", "[PER]."]
    assert not any(v in resultado for v in ("Juan", "Pérez", "99000001H", "Albacete", "Ruiz"))
    descarga = Registro.objects.get(operacion="descargar_resultado")
    assert descarga.trabajo == t.pk and descarga.detalle == {"tipo": "documento", "orden": 1}
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "Revisa el resultado antes de usarlo" in html and "Descargar el resultado" in html
    assert "expediente" not in html  # el nombre del fichero no aparece en el resultado


def test_pseudonimizar_con_datos_ficticios(client, cola):
    entrar(client, "usuario")
    t = rellenar(client, modo="pseudonimizar:sustituir")
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "terminado", t.documentos.get().error
    r = client.get(f"/trabajos/{t.pk}/documentos/1/")
    assert r["Content-Disposition"].endswith('"documento-001-pseudonimizado.pdf"')
    assert "Juan" not in texto(r.content)


def test_volver_al_primer_paso_permite_cambiar_el_fichero(client):
    entrar(client, "usuario")
    r = subir(client, "uno.pdf")
    base = r["Location"].removesuffix("modo/")
    html = client.get(f"{base}fichero/").content.decode()
    assert "Ya has subido «uno.pdf»" in html
    assert client.post(f"{base}fichero/", {})["Location"] == f"{base}modo/"  # sin elegir otro, sigue
    subir(client, "dos.pdf", url=f"{base}fichero/")
    t = Trabajo.objects.get()
    [d] = t.documentos.all()
    assert d.abrir(Contenido.Tipo.NOMBRE) == b"dos.pdf"


def test_un_fichero_no_valido_se_explica(client):
    entrar(client, "usuario")
    r = subir(client, "falso.pdf", b"hola")
    assert r.status_code == 200 and "«falso.pdf»" in r.content.decode()
    assert not Trabajo.objects.exists()


def test_barras_negras(client, cola):
    entrar(client, "usuario")
    t = rellenar(client, modo="anonimizar:enmascarar:barra")
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    resultado = texto(d.abrir(Contenido.Tipo.RESULTADO))
    assert resultado.split()[:3] == [",", "con", "DNI"] and "█" not in resultado


def test_un_borrador_vuelve_al_asistente(client):
    entrar(client, "usuario")
    pk = subir(client)["Location"].split("/")[2]
    assert client.get(f"/trabajos/{pk}/")["Location"] == f"/documento/{pk}/fichero/"


def test_modo_seguro_obligatorio(client, cola):
    guardar("proceso", {"modo_seguro": "obligatorio"})
    entrar(client, "usuario")
    r = subir(client)
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    html = client.get(f"{base}datos/").content.decode()
    assert "Obligatorio por decisión de la administración" in html
    client.post(f"{base}datos/", {"infotipos": ["PERSONA", "DNI", "LUGAR"]})
    t = Trabajo.objects.get()
    assert t.configuracion["salida"]["modo_seguro"] is True
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado" and "modo_seguro" in d.avisos
    with pymupdf.open(stream=d.abrir(Contenido.Tipo.RESULTADO)) as doc:
        assert len(doc[0].get_images()) == 1 and doc[0].get_text().strip() == ""
    assert "lector de pantalla" in client.get(f"/trabajos/{t.pk}/").content.decode()


def test_modo_seguro_con_capa_de_texto(client, cola):
    entrar(client, "usuario")
    t = rellenar(client, modo_seguro=True, capa_texto=True)
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado" and "modo_seguro_texto" in d.avisos
    resultado = texto(d.abrir(Contenido.Tipo.RESULTADO))
    assert "[PER]" in resultado and "Juan" not in resultado


def test_un_documento_demasiado_complejo(client, cola, monkeypatch):
    def agotar(*a, **kw):
        raise Limite("memoria")

    monkeypatch.setattr(documentos, "ejecutar", agotar)
    entrar(client, "usuario")
    t = rellenar(client)
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "fallido" and d.error == "documento_complejo"
    assert set(Contenido.objects.values_list("tipo", flat=True)) == {"nombre"}
    assert "dividirlo en partes" in client.get(f"/trabajos/{t.pk}/").content.decode()


def test_si_queda_un_dato_se_entrega_con_la_lista(client, cola, monkeypatch, caplog):
    monkeypatch.setattr(documentos, "tachaduras", lambda *a: [])  # no se tacha nada
    entrar(client, "usuario")
    t = rellenar(client)
    caplog.set_level(logging.INFO)
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado" and "datos_restantes" in d.avisos
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "Datos que la verificación encuentra en el resultado" in html
    assert re.search(r"<td>Albacete</td><td>[^<]+</td><td>En el texto", html)
    assert client.get(f"/trabajos/{t.pk}/documentos/1/").status_code == 200
    # El log explica la fuga con el tipo y la longitud del dato, y el tiempo de cada fase, sin ningún valor.
    assert "'infotipo': 'LUGAR', 'longitud': 8" in caplog.text
    assert re.search(r"tiempos del documento \S+: [\d.]+ s en total: .*verificar [\d.]+ s", caplog.text)
    assert not {"Juan", "Albacete", "Ruiz", "99000001H"} & set(re.findall(r"\w+", caplog.text))


def test_si_queda_un_dato_y_se_bloquea_no_se_entrega(client, cola, monkeypatch):
    monkeypatch.setattr(documentos, "tachaduras", lambda *a: [])
    guardar("proceso", {"verificacion": "bloquear"})
    entrar(client, "usuario")
    t = rellenar(client)
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "fallido" and d.error == "verificacion_fallo"
    assert d.abrir(Contenido.Tipo.RESULTADO) is None and d.abrir(Contenido.Tipo.RESTANTES) is None
    assert client.get(f"/trabajos/{t.pk}/documentos/1/").status_code == 404


def test_la_descarga_es_solo_de_su_propietario(client, cola):
    entrar(client, "usuario")
    t = rellenar(client)
    procesar(cola.pop())
    client.post("/salir/")
    entrar(client, "gestor")
    assert client.get(f"/trabajos/{t.pk}/documentos/1/").status_code == 404


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, cola, ancho, tmp_path):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})

    def comprobar():
        revisar(p)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    titulo, continuar = p.get_by_role("heading", level=1), p.get_by_role("button", name="Continuar")
    fichero = tmp_path / "expediente.pdf"
    fichero.write_bytes(pdf())
    entrar_en(p, "gestor")
    p.get_by_role("navigation").get_by_role("link", name="Anonimizar un documento").click()
    expect(titulo).to_have_text("Documento")
    comprobar()
    p.get_by_label(re.compile(r"^Documento:?$")).set_input_files(fichero)
    continuar.click()
    expect(titulo).to_have_text("Cómo ocultar los datos")
    p.get_by_label("Indicar el tipo de dato", exact=False).first.check()
    continuar.click()
    expect(titulo).to_have_text("Qué datos ocultar")
    comprobar()
    p.get_by_role("button", name="Procesar").click()
    expect(p.get_by_role("progressbar")).to_be_visible()
    comprobar()
    procesar(cola.pop())
    expect(p.get_by_role("link", name="Descargar el resultado")).to_be_visible()
    expect(p.locator("#anuncios")).to_have_text("Terminado")
    comprobar()
    with p.expect_download() as descarga:
        p.get_by_role("link", name="Descargar el resultado").click()
    assert descarga.value.suggested_filename == "documento-001-anonimizado.pdf"


def test_un_csv_por_el_asistente(client, cola):
    entrar(client, "usuario")
    datos = b"nombre,lugar\nAna Ruiz,Albacete\n"
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("lista.csv", datos, "text/csv")})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA", "LUGAR"]})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "terminado", t.documentos.get().error
    r = client.get(f"/trabajos/{t.pk}/documentos/1/")
    assert r["Content-Type"] == "text/csv" and r["X-Content-Type-Options"] == "nosniff"
    assert r["Content-Disposition"] == 'attachment; filename="documento-001-anonimizado.csv"'
    assert r.content.decode() == "nombre,lugar\n[PER],[LUG]\n"
