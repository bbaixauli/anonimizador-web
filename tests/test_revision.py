"""Revisión de lo detectado antes de generar el resultado (#38)."""

import re
from datetime import timedelta

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from playwright.sync_api import expect

from auditoria.models import Registro
from motor.deteccion import Deteccion
from motor.llm import Uso
from parametros.valores import guardar
from trabajos import modelo, revision
from trabajos.models import Consumo, Contenido, Trabajo
from trabajos.tareas import caducar_trabajos, procesar

TEXTO = "D. Juan Pérez Gil, con DNI 99000001H.\nFirma: D. Juan Pérez Gil.\nLugar: Albacete, junto a Ana Ruiz"
LINEAS = ["D. Juan Pérez Gil, con DNI 99000001H.", "Lugar: Albacete, junto a Ana Ruiz."]
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    llamadas = []

    def detectar(texto, configuracion, infotipos, avanzar):
        llamadas.append(texto)
        valores = {"PERSONA": "D. Juan Pérez Gil|Ana Ruiz", "LUGAR": "Albacete"}
        return [
            Deteccion(m.start(), m.end(), i, origen="llm")
            for i, patron in valores.items()
            if i in infotipos
            for m in re.finditer(patron, texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    return llamadas


def texto_con_revision(client, revisar="on", modo="anonimizar:tokenizar"):
    r = client.post("/texto/", {"texto": TEXTO})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": modo})
    datos = {"infotipos": ["PERSONA", "DNI", "LUGAR"]} | ({"revisar": revisar} if revisar else {})
    r = client.post(f"{base}datos/", datos)
    return Trabajo.objects.get(pk=r["Location"].split("/")[2])


def pdf(lineas=LINEAS) -> bytes:
    doc = pymupdf.open()
    p = doc.new_page()
    for i, linea in enumerate(lineas):
        p.insert_text((72, 100 + 20 * i), linea, fontsize=11)
    return doc.tobytes()


def documento_con_revision(client):
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("e.pdf", pdf(), "application/pdf")})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA", "DNI", "LUGAR"], "revisar": "on"})
    return Trabajo.objects.get(pk=r["Location"].split("/")[2])


def claves(t) -> dict[str, int]:
    """La clave de cada grupo de la revisión, por su valor."""
    d = revision.detecciones(t.documentos.get())
    return {g.valor: g.clave for g in revision.grupos(d)}


def test_texto_en_dos_fases(client, cola, detector):
    entrar(client, "usuario")
    Registro.objects.all().delete()
    t = texto_con_revision(client)
    assert t.configuracion["revisar"] is True
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == d.estado == "revision" and not t.visto
    assert t.caduca > timezone.now() + timedelta(hours=23)
    assert set(d.contenidos.values_list("tipo", flat=True)) == {"original", "detecciones"}
    assert Consumo.objects.get().estado == "reservado"
    assert len(mail.outbox) <= 1 and not Registro.objects.filter(operacion="terminar_trabajo").exists()
    assert "esperando a que revises lo detectado" in client.get("/trabajos/").content.decode()

    html = client.get(f"/trabajos/{t.pk}/revisar/").content.decode()
    assert "Ana Ruiz" in html and "Albacete" in html and "[se oculta: Nombres y apellidos]" in html
    t.refresh_from_db()
    assert t.visto
    c = claves(t)
    juan = c["D. Juan Pérez Gil"]
    (grupo,) = [g for g in revision.grupos(revision.detecciones(d)) if g.clave == juan]
    primera, segunda = (a.id for a in grupo.apariciones)
    r = client.post(
        f"/trabajos/{t.pk}/revisar/",
        {
            "accion": "confirmar",
            f"grupo-{c['Ana Ruiz']}": "ninguna",
            f"grupo-{juan}": "elegir",
            f"presente-{primera}": "1",
            f"presente-{segunda}": "1",
            f"aparicion-{primera}": "1",
            f"infotipo-{c['Albacete']}": "PERSONA",
        },
    )
    assert r.status_code == 302 and r["Location"] == f"/trabajos/{t.pk}/"
    t.refresh_from_db()
    assert t.estado == "en_cola" and t.caduca is None
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "terminado" and len(detector) == 1  # no se vuelve a detectar
    resultado = client.get(f"/trabajos/{t.pk}/resultado/").content.decode()
    assert resultado == "[PER], con DNI [DNI].\nFirma: D. Juan Pérez Gil.\nLugar: [PER], junto a Ana Ruiz"
    assert t.documentos.get().resumen == {"PERSONA": 2, "DNI": 1}
    assert set(Contenido.objects.values_list("tipo", flat=True)) == {"resultado"}
    assert Consumo.objects.get().estado == "consumido"
    registro = Registro.objects.get(operacion="revisar_trabajo")
    assert registro.detalle == {
        "tipo": "texto",
        "aplicadas": 3,
        "descartadas": 2,
        "cambiadas": 1,
        "anadidas": 0,
        "dibujadas": 0,
    }
    assert (
        "Juan" not in str(registro.detalle) and Registro.objects.filter(operacion="terminar_trabajo").exists()
    )


def test_la_vista_previa_no_guarda_nada(client, cola):
    entrar(client, "usuario")
    t = texto_con_revision(client)
    procesar(cola.pop())
    c = claves(t)
    r = client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "previa", f"grupo-{c['Ana Ruiz']}": "ninguna"})
    html = r.content.decode()
    assert r.status_code == 200 and 'Ana Ruiz<span class="etiqueta">[se deja]</span>' in html
    assert re.search(rf'id="grupo-{c["Ana Ruiz"]}-ninguna"[^>]* checked', html)
    t.refresh_from_db()
    assert t.estado == "revision" and not cola
    assert not Contenido.objects.filter(tipo="revision").exists()


def test_lo_que_no_se_entiende_se_oculta(client, cola):
    entrar(client, "usuario")
    t = texto_con_revision(client)
    procesar(cola.pop())
    c = claves(t)
    client.post(
        f"/trabajos/{t.pk}/revisar/",
        {"accion": "confirmar", f"grupo-{c['Ana Ruiz']}": "quizas", f"infotipo-{c['Albacete']}": "INVENTADO"},
    )
    procesar(cola.pop())
    resultado = client.get(f"/trabajos/{t.pk}/resultado/").content.decode()
    assert resultado == "[PER], con DNI [DNI].\nFirma: [PER].\nLugar: [LUG], junto a [PER]"


def test_solo_su_propietario_y_solo_pendiente(client, cola):
    entrar(client, "usuario")
    t = texto_con_revision(client)
    procesar(cola.pop())
    client.post("/salir/")
    entrar(client, "gestor")
    assert client.get(f"/trabajos/{t.pk}/revisar/").status_code == 404
    assert client.get(f"/trabajos/{t.pk}/revisar/0.png").status_code == 404
    assert client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "confirmar"}).status_code == 404
    client.post("/salir/")
    entrar(client, "usuario")
    client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "confirmar"})
    assert client.get(f"/trabajos/{t.pk}/revisar/").status_code == 404  # ya no está pendiente
    assert client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "confirmar"}).status_code == 404


def test_obligatoria_y_desactivada(client, cola):
    entrar(client, "usuario")
    guardar("proceso", {"revision": "obligatoria"})
    t = texto_con_revision(client, revisar=None)
    assert t.configuracion["revisar"] is True
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "revision"
    guardar("proceso", {"revision": "desactivada"})
    t = texto_con_revision(client)
    assert not t.configuracion["revisar"]
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "terminado"


def test_sin_revisar_caduca_y_no_consume(client, cola):
    entrar(client, "usuario")
    t = texto_con_revision(client)
    procesar(cola.pop())
    Trabajo.objects.filter(pk=t.pk).update(caduca=timezone.now() - timedelta(minutes=1))
    caducar_trabajos()
    assert not Trabajo.objects.exists() and not Contenido.objects.exists()
    assert Consumo.objects.get().estado == "anulado"


def test_cancelar_o_borrar_no_consume(client, cola):
    entrar(client, "usuario")
    t = texto_con_revision(client)
    procesar(cola.pop())
    client.post(f"/trabajos/{t.pk}/cancelar/")
    t.refresh_from_db()
    assert t.estado == "cancelado" and not Contenido.objects.exists()
    assert Consumo.objects.get().estado == "anulado"
    t = texto_con_revision(client)
    procesar(cola.pop())
    client.post(f"/trabajos/{t.pk}/borrar/")
    assert not Trabajo.objects.filter(pk=t.pk).exists()
    assert set(Consumo.objects.values_list("estado", flat=True)) == {"anulado"}


def test_documento_con_paginas(client, cola, detector):
    entrar(client, "usuario")
    t = documento_con_revision(client)
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "revision"
    html = client.get(f"/trabajos/{t.pk}/revisar/").content.decode()
    assert f'src="/trabajos/{t.pk}/revisar/0.png"' in html
    assert re.search(
        r'<rect x="\d+(\.\d+)?" y="\d+(\.\d+)?" width="[\d.]+" height="[\d.]+" class="zona-oculta" data-clave="\w+" data-aparicion="\d+-\d+">',
        html,
    )
    r = client.get(f"/trabajos/{t.pk}/revisar/0.png")
    assert r.status_code == 200 and r["Content-Type"] == "image/png" and r.content.startswith(b"\x89PNG")
    assert r["Cache-Control"] == "private, no-store"
    assert client.get(f"/trabajos/{t.pk}/revisar/1.png").status_code == 404
    c = claves(t)
    client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "confirmar", f"grupo-{c['Ana Ruiz']}": "ninguna"})
    procesar(cola.pop())
    t.refresh_from_db()
    d = t.documentos.get()
    assert t.estado == "terminado" and len(detector) == 1, d.error
    with pymupdf.open(stream=d.abrir(Contenido.Tipo.RESULTADO)) as doc:
        texto = doc[0].get_text()
    assert "Ana Ruiz" in texto and "Juan" not in texto and "99000001H" not in texto
    assert set(Contenido.objects.values_list("tipo", flat=True)) == {"nombre", "resultado"}


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, cola, ancho, tmp_path):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})

    def comprobar():
        revisar(p)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    fichero = tmp_path / "expediente.pdf"
    fichero.write_bytes(pdf())
    entrar_en(p, "usuario")
    p.ir("/documento/")
    p.get_by_label(re.compile(r"^Documento:?$")).set_input_files(fichero)
    p.get_by_role("button", name="Continuar").click()
    p.get_by_label("Indicar el tipo de dato", exact=False).first.check()
    p.get_by_role("button", name="Continuar").click()
    p.get_by_label("Revisar lo detectado antes de generar el resultado").check()
    p.get_by_role("button", name="Procesar").click()
    expect(p.get_by_role("progressbar")).to_be_visible()
    procesar(cola.pop())
    enlace = p.get_by_role("link", name="Revisar lo detectado")
    expect(enlace).to_be_visible()
    comprobar()
    enlace.click()
    expect(p.get_by_role("heading", level=1)).to_have_text("Revisar lo detectado")
    p.locator(".pagina-revision img").scroll_into_view_if_needed()
    expect(p.locator(".pagina-revision img")).to_have_js_property("complete", True)
    comprobar()
    # Con el teclado: «No ocultarlo» en el dato «Ana Ruiz» y vista previa.
    p.locator("#lista-datos summary").filter(has_text=re.compile("^Ana Ruiz")).focus()
    p.keyboard.press("Enter")
    ana = p.get_by_role("group", name=re.compile("^Ana Ruiz"))
    ana.get_by_label("No ocultarlo", exact=False).focus()
    p.keyboard.press("Space")
    expect(p.locator(".previa .queda")).to_have_text("Ana Ruiz[se deja]")  # sin pedir la página
    p.get_by_role("button", name="Vista previa", exact=True).focus()
    p.keyboard.press("Enter")
    expect(p.locator(".previa .queda")).to_have_text("Ana Ruiz[se deja]")
    comprobar()
    p.get_by_role("button", name="Confirmar y generar el resultado").click()
    expect(p.get_by_role("progressbar")).to_be_visible()
    procesar(cola.pop())
    expect(p.get_by_role("link", name="Descargar el resultado")).to_be_visible()
    comprobar()


@pytest.mark.parametrize("giro", [0, 90, 180, 270])
def test_las_zonas_coinciden_con_la_imagen_de_la_pagina(giro):
    """La zona de un dato cae sobre su texto en la imagen, aunque la página esté girada."""
    from PIL import Image

    from motor.extraccion import extraer
    from motor.redaccion import preparar
    from motor.vista import RESOLUCION, pagina

    doc = pymupdf.open()
    p = doc.new_page(width=400, height=600)
    p.insert_text((50, 100), "Firma de Ana Ruiz", fontsize=24)
    p.set_rotation(giro)
    datos = doc.tobytes()
    extraido = extraer(preparar(datos)[1])
    inicio = extraido["texto"].index("Ana Ruiz")
    d = {"texto": extraido["texto"], "extra": {"extraido": extraido}}
    d["hallazgos"] = [
        {
            "inicio": inicio,
            "fin": inicio + 8,
            "infotipo": "PERSONA",
            "entidad": "e",
            "confianza": 1,
            "origen": "",
        }
    ]
    (z,) = revision.zonas(d, revision.grupos(d), {})[0]["zonas"]
    info, png = pagina(datos, numero=0)
    escala = RESOLUCION / 72
    imagen = Image.open(__import__("io").BytesIO(png)).convert("L")
    assert imagen.size == (info["ancho"], info["alto"])
    recorte = imagen.crop(
        tuple(round(v * escala) for v in (z["x"], z["y"], z["x"] + z["ancho"], z["y"] + z["alto"]))
    )
    assert min(recorte.getdata()) < 100  # hay texto debajo
    fuera = imagen.crop((0, 0, 20, 20))
    assert min(fuera.getdata()) > 200
