import io
import re
import zipfile
from datetime import timedelta

import ldap
import pymupdf
import pytest
from ayuda_ldap import entrar
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from api.models import Token, resumen
from auditoria.models import Operacion, Registro
from motor.deteccion import Deteccion
from motor.llm import Uso
from parametros.valores import guardar
from trabajos import documentos, modelo
from trabajos.models import Trabajo
from trabajos.tareas import procesar

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]

NOMBRE = "Juan Pérez Gil"


@pytest.fixture(autouse=True)
def activa():
    guardar("api", {"activa": True})


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        return [
            Deteccion(m.start(), m.end(), "PERSONA", origen="llm") for m in re.finditer(NOMBRE, texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)


def pdf(texto=f"Comparece D. {NOMBRE}.") -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), texto, fontsize=11)
    return doc.tobytes()


def ficheros(n=2, contenido=None):
    return [SimpleUploadedFile(f"secreto-{i}.pdf", contenido or pdf(), "application/pdf") for i in range(n)]


def crear_token(client, usuario="usuario", modo="pseudonimizar:tokenizar", **campos) -> tuple[Token, str]:
    entrar(client, usuario)
    datos = {
        "nombre": "Registro",
        "caduca": (timezone.localdate() + timedelta(days=30)).isoformat(),
        "direcciones": "",
        "documentos_dia": 0,
        "documentos_mes": 0,
        "modo-modo": modo,
        "datos-infotipos": ["PERSONA"],
        "datos-coherente": "on",
    } | campos
    r = client.post("/api/tokens/nuevo/", datos)
    assert r.status_code == 200, r.content.decode()
    valor = re.search(r'value="(anon_[^"]+)"', r.content.decode())[1]
    return Token.objects.get(hash=resumen(valor)), valor


def api(valor) -> Client:
    return Client(headers={"Authorization": f"Bearer {valor}"})


def enviar(c, n=2, **cabeceras):
    return c.post("/api/v1/lotes/", {"ficheros": ficheros(n)}, headers=cabeceras)


def vaciar(cola):
    while cola:
        procesar(cola.pop(0))


def test_el_token_se_muestra_una_vez_y_solo_se_guarda_su_hash(client):
    token, valor = crear_token(client)
    assert token.hash == resumen(valor) and valor not in token.hash
    assert token.inicio == valor[:12]
    assert valor not in client.get("/api/tokens/").content.decode()
    assert token.configuracion["procedimiento"] == "pseudonimizar" and token.configuracion["coherente"]
    assert token.abrir_privado()["infotipos"].keys() == {"PERSONA"}
    assert Registro.objects.filter(operacion=Operacion.CREAR_TOKEN, detalle__token=str(token.pk)).exists()


def test_desactivada_por_defecto(client):
    _, valor = crear_token(client)
    guardar("api", {"activa": False})
    r = enviar(api(valor))
    assert r.status_code == 503 and r.json()["error"]["codigo"] == "api_desactivada"
    assert client.get("/api/tokens/nuevo/").status_code == 404


def test_sin_token_o_con_uno_que_no_vale(client):
    assert Client().get("/api/v1/lotes/00000000-0000-0000-0000-000000000000/").status_code == 401
    r = api("anon_inventado").get("/api/v1/lotes/00000000-0000-0000-0000-000000000000/")
    assert r.status_code == 401 and r.json()["error"]["codigo"] == "token_no_valido"

    token, valor = crear_token(client)
    Token.objects.filter(pk=token.pk).update(caduca=timezone.now() - timedelta(seconds=1))
    assert enviar(api(valor)).json()["error"]["codigo"] == "token_no_valido"

    token, valor = crear_token(client, nombre="Otro")
    assert client.post(f"/api/tokens/{token.pk}/revocar/").status_code == 302
    assert enviar(api(valor)).status_code == 401
    assert Registro.objects.filter(
        operacion=Operacion.ACCESO_DENEGADO, detalle__canal="api", detalle__token=str(token.pk)
    ).exists()


def test_solo_desde_las_direcciones_permitidas(client, cola):
    _, valor = crear_token(client, direcciones="10.0.0.0/24")
    assert enviar(api(valor)).json()["error"]["codigo"] == "direccion_no_permitida"
    _, valor = crear_token(client, nombre="Local", direcciones="127.0.0.1")
    assert enviar(api(valor)).status_code == 201


def test_la_baja_en_el_directorio_corta_el_token(client, directorio, cola):
    _, valor = crear_token(client, usuario="temporal")
    assert enviar(api(valor)).status_code == 201
    directorio.modify_s(directorio.grupo, [(ldap.MOD_DELETE, "member", [directorio.persona.encode()])])
    cache.clear()
    r = enviar(api(valor))
    assert r.status_code == 403 and r.json()["error"]["codigo"] == "cuenta_sin_acceso"


def test_crear_consultar_y_descargar(client, cola):
    token, valor = crear_token(client)
    c = api(valor)
    r = enviar(c)
    assert r.status_code == 201, r.content
    lote = r.json()
    assert r["Location"] == f"/api/v1/lotes/{lote['id']}/"
    assert [d["posicion"] for d in lote["documentos"]] == [1, 2]
    t = Trabajo.objects.get(pk=lote["id"])
    assert t.token == token and t.tipo == Trabajo.Tipo.LOTE
    assert c.get(f"/api/v1/lotes/{t.pk}/zip/").json()["error"]["codigo"] == "lote_en_proceso"

    vaciar(cola)
    estado = c.get(f"/api/v1/lotes/{t.pk}/").json()
    assert estado["estado"] == "terminado"
    assert all(d["estado"] == "terminado" and d["datos"] == {"PERSONA": 1} for d in estado["documentos"])
    r = c.get(f"/api/v1/lotes/{t.pk}/zip/")
    assert r.status_code == 200 and r["Content-Type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(b"".join(r.streaming_content)))
    assert "documento-001-pseudonimizado.pdf" in z.namelist()
    texto = pymupdf.open(stream=z.read("documento-001-pseudonimizado.pdf")).get_page_text(0)
    assert NOMBRE not in texto
    registros = Registro.objects.filter(detalle__canal="api", detalle__token=str(token.pk))
    assert {Operacion.CREAR_TRABAJO, Operacion.DESCARGAR_RESULTADO} <= set(
        registros.values_list("operacion", flat=True)
    )


def test_los_datos_que_quedan_se_indican(client, cola, monkeypatch):
    monkeypatch.setattr(documentos, "tachaduras", lambda *a: [])  # no se tacha nada
    _token, valor = crear_token(client)
    c = api(valor)
    t = enviar(c, n=1).json()
    vaciar(cola)
    d = c.get(f"/api/v1/lotes/{t['id']}/").json()["documentos"][0]
    assert d["estado"] == "terminado" and "datos_restantes" in d["avisos"]
    restante = d["datos_restantes"][0]
    assert NOMBRE in restante["dato"] and restante["infotipo"] == "PERSONA" and "texto" in restante["lugares"]
    html = client.get(f"/trabajos/{t['id']}/").content.decode()
    assert "Ver los datos que encuentra la verificación" in html and NOMBRE in html


def test_la_configuracion_es_la_del_token(client, cola):
    _, valor = crear_token(client, modo="anonimizar:tokenizar", **{"datos-excepciones": "Ayuntamiento"})
    t = Trabajo.objects.get(pk=enviar(api(valor), 1).json()["id"])
    assert t.configuracion["procedimiento"] == "anonimizar"
    assert t.abrir_privado()["excepciones"] == [{"termino": "Ayuntamiento"}]
    # La petición no puede cambiarla.
    r = api(valor).post("/api/v1/lotes/", {"ficheros": ficheros(1), "modo": "pseudonimizar:tokenizar"})
    assert Trabajo.objects.get(pk=r.json()["id"]).configuracion["procedimiento"] == "anonimizar"


def test_solo_sus_lotes(client, cola):
    _, uno = crear_token(client)
    _, otro = crear_token(client, nombre="Otro")
    lote = enviar(api(uno)).json()["id"]
    for metodo in ("get", "delete"):
        r = getattr(api(otro), metodo)(f"/api/v1/lotes/{lote}/")
        assert r.status_code == 404 and r.json()["error"]["codigo"] == "no_encontrado"
    assert api(otro).get(f"/api/v1/lotes/{lote}/zip/").status_code == 404
    assert Trabajo.objects.filter(pk=lote).exists()


def test_idempotencia(client, cola):
    _token, valor = crear_token(client)
    c = api(valor)
    primero = enviar(c, **{"Idempotency-Key": "envio-1"})
    segundo = enviar(c, **{"Idempotency-Key": "envio-1"})
    assert (primero.status_code, segundo.status_code) == (201, 200)
    assert primero.json()["id"] == segundo.json()["id"] and Trabajo.objects.count() == 1
    assert enviar(c, **{"Idempotency-Key": "envio-2"}).status_code == 201
    assert enviar(c, **{"Idempotency-Key": "x" * 101}).json()["error"]["codigo"] == "idempotencia_no_valida"


def test_rechazos_por_posicion_sin_nombres(client, cola):
    _token, valor = crear_token(client)
    malos = [*ficheros(1), SimpleUploadedFile("secreto-mal.pdf", b"no es un pdf", "application/pdf")]
    r = api(valor).post("/api/v1/lotes/", {"ficheros": malos})
    assert r.status_code == 400
    error = r.json()["error"]
    assert error["codigo"] == "ficheros_rechazados" and [d["posicion"] for d in error["documentos"]] == [2]
    assert "secreto" not in r.content.decode() and not Trabajo.objects.exists()
    assert api(valor).post("/api/v1/lotes/", {}).json()["error"]["codigo"] == "sin_ficheros"
    guardar("documentos", {"ficheros": 1})
    assert enviar(api(valor)).json()["error"]["codigo"] == "demasiados_ficheros"


def test_limites_del_token(client, cola):
    token, valor = crear_token(client, documentos_dia=3)
    assert enviar(api(valor)).status_code == 201
    r = enviar(api(valor))
    assert r.status_code == 429 and r.json()["error"]["codigo"] == "limite_superado"
    assert Trabajo.objects.count() == 1
    assert Registro.objects.filter(operacion=Operacion.SUPERAR_LIMITE, detalle__token=str(token.pk)).exists()


def test_borrar(client, cola):
    _token, valor = crear_token(client)
    c = api(valor)
    lote = enviar(c).json()["id"]
    r = c.delete(f"/api/v1/lotes/{lote}/")
    assert r.status_code == 204 and not Trabajo.objects.filter(pk=lote).exists()
    assert c.get(f"/api/v1/lotes/{lote}/").status_code == 404


def test_documentacion_y_openapi(client):
    crear_token(client)
    assert "Idempotency-Key" in client.get("/api/").content.decode()
    especificacion = Client().get("/api/v1/openapi.json").json()
    assert especificacion["openapi"].startswith("3.1")
    assert set(especificacion["paths"]) == {"/lotes/", "/lotes/{id}/", "/lotes/{id}/zip/"}


def test_el_lote_se_acepta_al_momento_y_se_comprueba_despues(client, cola, monkeypatch):
    from trabajos.tareas import validar

    pendientes = []
    monkeypatch.setattr(validar, "apply_async", lambda args, **kw: pendientes.append(args[0]))
    _token, valor = crear_token(client)
    c = api(valor)
    r = enviar(c)
    assert r.status_code == 202, r.content
    lote = r.json()
    assert lote["estado"] == "validando" and {d["estado"] for d in lote["documentos"]} == {"validando"}
    assert c.get(f"/api/v1/lotes/{lote['id']}/zip/").json()["error"]["codigo"] == "lote_en_proceso"
    for pk in pendientes:
        validar(pk)
    assert c.get(f"/api/v1/lotes/{lote['id']}/").json()["estado"] == "en_cola"
    vaciar(cola)
    assert c.get(f"/api/v1/lotes/{lote['id']}/").json()["estado"] == "terminado"


def test_un_fichero_rechazado_al_comprobarlo_rechaza_el_lote(client, cola):
    guardar("documentos", {"paginas": 1})
    _token, valor = crear_token(client)
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page().insert_text((72, 100), NOMBRE)
    c = api(valor)
    r = c.post(
        "/api/v1/lotes/", {"ficheros": [*ficheros(1), SimpleUploadedFile("secreto.pdf", doc.tobytes())]}
    )
    lote = c.get(r["Location"]).json()
    assert lote["estado"] == "rechazado" and lote["motivo"]["codigo"] == "ficheros_rechazados"
    assert [d["estado"] for d in lote["documentos"]] == ["cancelado", "rechazado"]
    assert lote["documentos"][1]["error"]["codigo"] == "paginas"
    assert "secreto" not in str(lote) and not cola
    assert c.get(r["Location"] + "zip/").json()["error"]["codigo"] == "sin_resultados"
