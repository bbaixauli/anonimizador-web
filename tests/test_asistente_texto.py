import re

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from django.contrib.auth import get_user_model
from playwright.sync_api import expect

from auditoria.models import Registro
from catalogo.models import Perfil
from catalogo.predefinidos import NOMBRES
from motor.deteccion import Deteccion
from motor.infotipos import INFOTIPOS
from motor.llm import Uso
from parametros.valores import guardar
from trabajos import modelo
from trabajos.models import Contenido, Correspondencias, Trabajo
from trabajos.tareas import procesar
from usuarios.sesion import ACTIVIDAD

TEXTO = "D. Juan Pérez Gil, con DNI 99000001H.\r\nFirma: Juan Pérez <b>\r\nLugar: Albacete, junto a Ana Ruiz"
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    """Modelo que reconoce unos pocos valores."""
    uso = Uso()

    def detectar(texto, configuracion, infotipos, avanzar):
        avanzar(0.5)
        valores = {"PERSONA": "D. Juan Pérez Gil|Ana Ruiz", "LUGAR": "Albacete"}
        return [
            Deteccion(m.start(), m.end(), i, origen="llm")
            for i, patron in valores.items()
            if i in infotipos
            for m in re.finditer(patron, texto)
        ], uso

    monkeypatch.setattr(modelo, "detectar", detectar)
    return uso


def rellenar(
    client, modo="anonimizar:tokenizar", infotipos=("PERSONA", "DNI", "LUGAR"), excepciones="", texto=TEXTO
):
    r = client.post("/texto/", {"texto": texto})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": modo})
    return client.post(f"{base}datos/", {"infotipos": infotipos, "excepciones": excepciones})


def resultado(client, cola, **kw) -> tuple[Trabajo, str]:
    r = rellenar(client, **kw)
    procesar(cola.pop())
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    return t, client.get(f"/trabajos/{t.pk}/resultado/").content.decode()


def test_anonimizar(client, cola):
    entrar(client, "usuario")
    Registro.objects.all().delete()
    t, texto = resultado(client, cola)
    assert texto == "[PER], con DNI [DNI].\nFirma: [PER] <b>\nLugar: [LUG], junto a [PER]"
    assert t.estado == "terminado" and t.documentos.get().resumen == {"PERSONA": 3, "DNI": 1, "LUGAR": 1}
    assert set(Contenido.objects.values_list("tipo", flat=True)) == {"resultado"}  # el original se ha borrado
    assert "pasos" not in t.abrir_privado() and not Correspondencias.objects.exists()
    assert [r.operacion for r in Registro.objects.order_by("pk")] == [
        "crear_trabajo",
        "terminar_trabajo",
        "descargar_resultado",
    ]
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "<mark>[PER]</mark>" in html and "&lt;b&gt;" in html
    assert "Revisa el resultado" in html and "Nombres y apellidos" in html


def test_pseudonimizar(client, cola):
    entrar(client, "usuario")
    _, texto = resultado(client, cola, modo="pseudonimizar:tokenizar")
    assert texto == "[PER_1], con DNI [DNI_1].\nFirma: [PER_1] <b>\nLugar: [LUG_1], junto a [PER_2]"
    assert Correspondencias.objects.exists()


def test_excepciones_e_infotipos(client, cola):
    entrar(client, "usuario")
    t, texto = resultado(
        client, cola, infotipos=["PERSONA", "LUGAR"], excepciones="ALBACETE\n\n  ana   ruiz "
    )
    assert texto == "[PER], con DNI 99000001H.\nFirma: [PER] <b>\nLugar: Albacete, junto a Ana Ruiz"
    # Las excepciones pueden ser datos personales: solo se guardan cifradas.
    assert "ruiz" not in str(t.configuracion).lower() and b"ruiz" not in bytes(t.privado).lower()


@pytest.mark.parametrize(
    "modo",
    [
        "anonimizar:enmascarar:asteriscos",
        "anonimizar:enmascarar:barra",
        "anonimizar:sustituir",
        "pseudonimizar:sustituir",
    ],
)
def test_todos_los_modos(client, cola, modo):
    entrar(client, "usuario")
    t, texto = resultado(client, cola, modo=modo)
    assert t.estado == "terminado"
    assert not re.search("Juan|Pérez|99000001|Albacete|Ruiz", texto)


def test_solo_se_aceptan_combinaciones_validas(client):
    entrar(client, "usuario")
    r = client.post("/texto/", {"texto": "Hola"})
    for modo in ("pseudonimizar:enmascarar:barra", "", "x"):
        assert client.post(r["Location"], {"modo": modo}).status_code == 200  # muestra el error
    assert "pseudonimizar:enmascarar" not in client.get(r["Location"]).content.decode()


def test_se_vuelve_atras_sin_perder_nada(client, cola):
    entrar(client, "usuario")
    modo = client.post("/texto/", {"texto": TEXTO})["Location"]
    contenido = client.post(modo, {"modo": "anonimizar:sustituir", "atras": "1"})["Location"]
    assert "Juan Pérez Gil" in client.get(contenido).content.decode()
    assert 'value="anonimizar:sustituir" required' in client.get(modo).content.decode().replace(
        "checked", "required"
    )
    assert b"Juan" not in bytes(Trabajo.objects.get().privado)  # también cifrado mientras se prepara


def test_el_texto_tiene_un_limite(client):
    entrar(client, "usuario")
    guardar("documentos", {"caracteres": 1000})
    r = client.post("/texto/", {"texto": "ñ\r\n" * 501})
    assert "Sobran 2 caracteres" in r.content.decode()
    assert client.post("/texto/", {"texto": " \r\n "}).status_code == 200
    assert client.post("/texto/", {"texto": "ñ\r\n" * 500}).status_code == 302


def test_enviar_dos_veces_no_duplica(client, cola):
    entrar(client, "usuario")
    destino = rellenar(client)["Location"]
    pk = destino.split("/")[2]
    r = client.post(f"/texto/{pk}/datos/", {"infotipos": ["DNI"]})
    assert r["Location"] == destino and len(cola) == 1


def test_un_borrador_ajeno_no_existe(client):
    entrar(client, "usuario")
    ruta = client.post("/texto/", {"texto": TEXTO})["Location"]
    client.post("/salir/")
    entrar(client, "gestor")
    assert client.get(ruta).status_code == client.post(ruta, {}).status_code == 404
    client.post("/salir/")
    entrar(client, "auditor")
    assert client.get("/texto/").status_code == 403


def test_avisos(client, cola, detector):
    entrar(client, "usuario")
    detector.no_localizadas.append("PERSONA: Pepe")
    t, _ = resultado(client, cola)
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "no se ha encontrado en el texto" in html and "Pepe" not in html
    t, _ = resultado(client, cola, texto="Nada que ocultar")
    assert "No se ha encontrado ningún dato" in client.get(f"/trabajos/{t.pk}/").content.decode()


def test_consultar_el_estado_no_alarga_la_sesion(client, cola):
    entrar(client, "usuario")
    destino = rellenar(client)["Location"]
    s = client.session
    s[ACTIVIDAD] -= 600
    s.save()
    antes = s[ACTIVIDAD]
    client.get(destino, headers={"X-Sondeo": "1", "HX-Request": "true"})
    assert client.session[ACTIVIDAD] == antes
    client.get(destino)
    assert client.session[ACTIVIDAD] > antes
    client.cookies.clear()
    r = client.get(destino, headers={"X-Sondeo": "1", "HX-Request": "true"})
    assert r.status_code == 200 and r["HX-Refresh"] == "true"


def test_el_navegador_no_guarda_las_paginas(client):
    entrar(client, "usuario")
    assert client.get("/texto/")["Cache-Control"] == "no-store"


def test_todos_los_infotipos_tienen_nombre():
    assert set(NOMBRES) == set(INFOTIPOS)


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, cola, ancho):
    p = web
    p.context.grant_permissions(["clipboard-read", "clipboard-write"])
    p.set_viewport_size({"width": ancho, "height": 800})

    def comprobar():
        revisar(p)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    titulo, continuar = p.get_by_role("heading", level=1), p.get_by_role("button", name="Continuar")
    perfil = Perfil(nombre="Solo DNI")
    perfil.poner({"infotipos": ["DNI"], "listas": [], "excepciones": []})
    perfil.save()
    entrar_en(p, "gestor")
    p.get_by_role("navigation").get_by_role("link", name="Anonimizar un texto").click()
    comprobar()
    p.get_by_label("Texto").fill(TEXTO.replace("\r", ""))
    continuar.click()
    expect(titulo).to_have_text("Cómo ocultar los datos")
    comprobar()
    p.get_by_label("Indicar el tipo de dato y un número").check()
    continuar.click()
    expect(titulo).to_have_text("Qué datos ocultar")
    nombres = p.get_by_label("Nombres y apellidos")
    expect(nombres).to_be_checked()
    comprobar()
    p.get_by_label("Perfil").select_option(label="Solo DNI (global)")
    p.get_by_role("button", name="Aplicar el perfil").click()
    expect(nombres).not_to_be_checked()
    expect(p.get_by_label("DNI", exact=True)).to_be_checked()
    comprobar()
    nombres.check()  # ajuste solo para este trabajo
    p.get_by_role("button", name="Procesar").click()
    expect(p.get_by_role("progressbar")).to_be_visible()
    comprobar()
    assert get_user_model().objects.get().trabajos.get().estado == "en_cola"
    procesar(cola.pop())
    # La página se actualiza y lo anuncia sin recargar.
    region = p.get_by_role("region", name="Resultado", exact=True)
    expect(region).to_contain_text("[PER_1], con DNI [DNI_1].")
    expect(p.locator("#anuncios")).to_have_text("Terminado")
    comprobar()
    p.get_by_role("button", name="Copiar").click()
    expect(p.locator("#resultado-copiado")).to_have_text("Copiado")
    assert p.evaluate("navigator.clipboard.readText()").startswith(
        "[PER_1], con DNI [DNI_1].\nFirma: [PER_1] <b>"
    )
    p.get_by_role("link", name="Borrar la tabla").click()
    comprobar()
