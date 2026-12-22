"""Datos y zonas añadidos a mano al revisar (#39)."""

import io
import json
import re

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from playwright.sync_api import expect

from auditoria.models import Registro
from catalogo.models import ListaExcepciones
from motor.deteccion import Deteccion
from motor.extraccion import extraer
from motor.llm import Uso
from motor.redaccion import preparar
from trabajos import modelo, revision
from trabajos.models import Contenido, Trabajo
from trabajos.tareas import procesar

TEXTO = "D. Juan Pérez Gil, con DNI 99000001H.\nFirma: Expediente Azul.\nLugar: Albacete, junto a Ana Ruiz"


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


# --- Sin base de datos


def test_buscar_terminos():
    texto = "Ana  Ruiz y ANA RUIZ, pero no Anabel Ruiz ni ana ruizgil."
    assert [texto[a:b] for a, b in revision.buscar(texto, "ana ruiz")] == ["Ana  Ruiz", "ANA RUIZ"]
    assert revision.buscar(texto, "   ") == []
    assert revision.buscar("a.b (c)", "(c)") == [(4, 7)]


def _d(texto, hallazgos=(), paginas=None):
    extra = {"extraido": {"posiciones": [], "paginas": paginas}} if paginas else {}
    return {"texto": texto, "hallazgos": list(hallazgos), "extra": extra}


def _h(a, b, infotipo="PERSONA", origen="llm"):
    return {"inicio": a, "fin": b, "infotipo": infotipo, "entidad": "e", "confianza": 1, "origen": origen}


def test_un_termino_anadido_absorbe_lo_que_se_le_solapa():
    texto = "Firma: D.ª Ana Ruiz Gil, y Ana Ruiz otra vez."
    d = _d(texto, [_h(11, 19)])  # «Ana Ruiz»
    anadidos = [{"tipo": "termino", "texto": "Ruiz Gil", "infotipo": "PERSONA"}]
    hallazgos = revision.con_anadidos(d, anadidos)["hallazgos"]
    assert [(texto[h["inicio"] : h["fin"]], h["origen"]) for h in hallazgos] == [("Ana Ruiz Gil", "manual")]
    anadidos.append({"tipo": "termino", "texto": "ana ruiz", "infotipo": "LUGAR"})
    hallazgos = revision.con_anadidos(d, anadidos)["hallazgos"]
    assert [(texto[h["inicio"] : h["fin"]], h["infotipo"]) for h in hallazgos] == [
        ("Ana Ruiz Gil", "PERSONA"),  # ya lo cubre el primero
        ("Ana Ruiz", "LUGAR"),
    ]


def test_lo_anadido_que_no_es_valido_se_descarta():
    paginas = [{"ancho": 600, "alto": 800, "rotacion": 0}]
    d = _d("Hola", paginas=paginas)
    valido = [
        {"tipo": "termino", "texto": " Hola ", "infotipo": "PERSONA"},
        {"tipo": "zona", "pagina": 0, "caja": [-5, 10, 700, 20]},
    ]
    basura = [
        {"tipo": "termino", "texto": "x" * 201, "infotipo": "PERSONA"},
        {"tipo": "termino", "texto": "Hola", "infotipo": "INVENTADO"},
        {"tipo": "zona", "pagina": 1, "caja": [0, 0, 10, 10]},
        {"tipo": "zona", "pagina": True, "caja": [0, 0, 10, 10]},
        {"tipo": "zona", "pagina": 0, "caja": [0, 0, 0.5, 10]},
        {"tipo": "zona", "pagina": 0, "caja": ["0", 0, 10, 10]},
        {"tipo": "otra"},
        "texto",
    ]
    assert revision.leer_anadidos(json.dumps(valido + basura), d, {"PERSONA": "Persona"}) == [
        {"tipo": "termino", "texto": "Hola", "infotipo": "PERSONA"},
        {"tipo": "zona", "pagina": 0, "caja": [0.0, 10.0, 600.0, 20.0]},
    ]
    assert revision.leer_anadidos("{no es json", d, {}) == []
    assert revision.leer_anadidos('{"tipo": "zona"}', d, {}) == []


@pytest.mark.parametrize("giro", [0, 90, 180, 270])
def test_girar_y_desgirar(giro):
    pagina = {"ancho": 800, "alto": 600, "rotacion": giro} if giro in (90, 270) else {}
    pagina = pagina or {"ancho": 600, "alto": 800, "rotacion": giro}
    caja = (10, 20, 110, 70)
    assert revision.desgirar(revision.girar(caja, pagina), pagina) == caja


def test_zona_en_porcentaje():
    d = _d("x", paginas=[{"ancho": 600, "alto": 800, "rotacion": 0}])
    datos = {"zona-pagina": "1", "zona-x": "10", "zona-y": "50", "zona-ancho": "20,5", "zona-alto": "5"}
    assert revision.zona_en_porcentaje(datos, d) == {"tipo": "zona", "pagina": 0, "caja": [60, 400, 183, 440]}
    assert revision.zona_en_porcentaje(datos | {"zona-pagina": "2"}, d) is None
    assert revision.zona_en_porcentaje(datos | {"zona-x": "120"}, d) is None
    assert revision.zona_en_porcentaje(datos | {"zona-alto": ""}, d) is None


# --- Con la aplicación


def texto_en_revision(client, cola):
    r = client.post("/texto/", {"texto": TEXTO})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA", "DNI", "LUGAR"], "revisar": "on"})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    procesar(cola.pop())
    return t


def oculto(html: str, nombre: str) -> str:
    valor = re.search(rf'name="{nombre}" value="([^"]*)"', html).group(1)
    return valor.replace("&quot;", '"').replace("&amp;", "&").replace("&#x27;", "'")


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_anadir_deshacer_rehacer_y_confirmar(client, cola):
    entrar(client, "usuario")
    t = texto_en_revision(client, cola)
    url = f"/trabajos/{t.pk}/revisar/"
    html = client.post(
        url, {"accion": "anadir_termino", "nuevo-texto": "expediente azul", "nuevo-infotipo": "PERSONA"}
    ).content.decode()
    assert 'Expediente Azul<span class="etiqueta">[se oculta: Nombres y apellidos]' in html
    assert "añadido a mano" in html
    html = client.post(
        url,
        {
            "accion": "anadir_termino",
            "nuevo-texto": "Lugar",
            "nuevo-infotipo": "LUGAR",
            "anadidos": oculto(html, "anadidos"),
        },
    ).content.decode()
    assert len(json.loads(oculto(html, "anadidos"))) == 2
    html = client.post(
        url,
        {"accion": "deshacer", "anadidos": oculto(html, "anadidos"), "deshechos": oculto(html, "deshechos")},
    ).content.decode()
    assert len(json.loads(oculto(html, "anadidos"))) == 1 and len(json.loads(oculto(html, "deshechos"))) == 1
    assert "Lugar<span" not in html
    html = client.post(
        url,
        {"accion": "rehacer", "anadidos": oculto(html, "anadidos"), "deshechos": oculto(html, "deshechos")},
    ).content.decode()
    assert json.loads(oculto(html, "deshechos")) == [] and "Lugar<span" in html
    # Lo que no aparece no se añade.
    r = client.post(url, {"accion": "anadir_termino", "nuevo-texto": "Zaragoza", "nuevo-infotipo": "LUGAR"})
    assert "no aparece en el documento" in r.content.decode()
    Registro.objects.all().delete()
    client.post(url, {"accion": "confirmar", "anadidos": oculto(html, "anadidos")})
    t.refresh_from_db()
    assert t.estado == "en_cola"
    procesar(cola.pop())
    resultado = client.get(f"/trabajos/{t.pk}/resultado/").content.decode()
    assert resultado == "[PER], con DNI [DNI].\nFirma: [PER].\n[LUG]: [LUG], junto a [PER]"
    assert t.documentos.get().resumen == {"PERSONA": 3, "DNI": 1, "LUGAR": 2}
    detalle = Registro.objects.get(operacion="revisar_trabajo").detalle
    assert detalle["anadidas"] == 2 and detalle["dibujadas"] == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_guardar_lo_descartado_como_excepcion(client, cola):
    entrar(client, "usuario")
    for _ in range(2):
        t = texto_en_revision(client, cola)
        d = revision.detecciones(t.documentos.get())
        clave = next(g.clave for g in revision.grupos(d) if g.valor == "Ana Ruiz")
        otra = next(g.clave for g in revision.grupos(d) if g.valor == "Albacete")
        client.post(
            f"/trabajos/{t.pk}/revisar/",
            {
                "accion": "confirmar",
                f"grupo-{clave}": "ninguna",
                f"excepcion-{clave}": "1",
                f"excepcion-{otra}": "1",  # se oculta: no se guarda
            },
        )
    (lista,) = ListaExcepciones.objects.filter(propietario__username="usuario")
    assert lista.nombre == "Descartados al revisar" and lista.abrir()["terminos"] == ["Ana Ruiz"]
    assert [r.operacion for r in Registro.objects.filter(operacion__endswith="_lista").order_by("pk")] == [
        "crear_lista",
        "cambiar_lista",
    ]
    assert "Ana Ruiz" not in str(list(Registro.objects.values_list("detalle", flat=True)))


def pdf_con_firma(giro=0) -> bytes:
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=800)
    p.insert_text((72, 100), "D. Juan Pérez Gil, con DNI 99000001H.", fontsize=11)
    p.insert_text((72, 300), "Sello oficial", fontsize=14)
    # Una firma manuscrita: un trazo y una imagen roja.
    p.draw_bezier((80, 400), (130, 360), (160, 440), (220, 400), color=(0, 0, 1), width=2)
    png = io.BytesIO()
    Image.new("RGB", (60, 30), (255, 0, 0)).save(png, "PNG")
    p.insert_image(pymupdf.Rect(300, 380, 360, 410), stream=png.getvalue())
    p.insert_text((72, 600), "Fin del documento", fontsize=11)
    p.set_rotation(giro)
    return doc.tobytes()


def documento_en_revision(client, cola, datos):
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("e.pdf", datos, "application/pdf")})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA", "DNI"], "revisar": "on"})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    procesar(cola.pop())
    t.refresh_from_db()
    assert t.estado == "revision"
    return t


def porcentajes(caja, pagina) -> dict:
    """Los campos de la zona para una caja en puntos de la página como se ve."""
    x0, y0, x1, y1 = caja
    a, b = pagina["ancho"], pagina["alto"]
    return {
        "zona-pagina": "1",
        "zona-x": f"{100 * x0 / a:.3f}",
        "zona-y": f"{100 * y0 / b:.3f}",
        "zona-ancho": f"{100 * (x1 - x0) / a:.3f}",
        "zona-alto": f"{100 * (y1 - y0) / b:.3f}",
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_una_zona_elimina_lo_que_hay_debajo(client, cola):
    entrar(client, "usuario")
    t = documento_en_revision(client, cola, pdf_con_firma())
    url = f"/trabajos/{t.pk}/revisar/"
    pagina = {"ancho": 600, "alto": 800}
    html = client.post(
        url, {"accion": "anadir_zona"} | porcentajes((70, 350, 370, 450), pagina)
    ).content.decode()
    assert "Zona en la página 1" in html and 'class="zona-dibujada"' in html
    client.post(url, {"accion": "confirmar", "anadidos": oculto(html, "anadidos")})
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    with pymupdf.open(stream=d.abrir(Contenido.Tipo.RESULTADO)) as doc:
        p = doc[0]
        texto = p.get_text()
        zona = pymupdf.Rect(70, 350, 370, 450)
        trazos = [x for x in p.get_drawings() if x["rect"].intersects(zona)]
        assert all(x["fill"] == (0.0, 0.0, 0.0) and x["rect"] in zona for x in trazos)  # solo la barra
        pix = p.get_pixmap(clip=pymupdf.Rect(305, 385, 355, 405))
        assert set(pix.samples) == {0}  # la imagen se ha pintado de negro
        for xref, *_resto in p.get_images():
            info = doc.extract_image(xref)
            img = Image.open(io.BytesIO(info["image"])).convert("RGB")
            assert (255, 0, 0) not in set(img.getdata())  # también en sus píxeles
    assert "Sello oficial" in texto and "Fin del documento" in texto and "Juan" not in texto


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
@pytest.mark.parametrize("giro", [90, 270])
def test_una_zona_en_una_pagina_girada(client, cola, giro):
    entrar(client, "usuario")
    datos = pdf_con_firma(giro)
    t = documento_en_revision(client, cola, datos)
    extraido = extraer(preparar(datos)[1])
    pagina = extraido["paginas"][0]
    i = extraido["texto"].index("Sello oficial")
    cajas = [p[1:5] for p in extraido["posiciones"][i : i + 13] if p]
    sin_girar = (
        min(c[0] for c in cajas) - 2,
        min(c[1] for c in cajas) - 2,
        max(c[2] for c in cajas) + 2,
        max(c[3] for c in cajas) + 2,
    )
    # Como se ve en la pantalla, donde se dibuja.
    html = client.post(
        f"/trabajos/{t.pk}/revisar/",
        {"accion": "anadir_zona"} | porcentajes(revision.girar(sin_girar, pagina), pagina),
    ).content.decode()
    client.post(f"/trabajos/{t.pk}/revisar/", {"accion": "confirmar", "anadidos": oculto(html, "anadidos")})
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    with pymupdf.open(stream=d.abrir(Contenido.Tipo.RESULTADO)) as doc:
        texto = doc[0].get_text()
    assert "Sello" not in texto and "Fin del documento" in texto


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_con_navegador(web, cola, tmp_path):
    p = web
    fichero = tmp_path / "expediente.pdf"
    fichero.write_bytes(pdf_con_firma())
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
    p.get_by_role("link", name="Revisar lo detectado").click()
    revisar(p)
    # Seleccionar en el texto y usarlo como dato.
    p.get_by_role("tab", name="Texto").click()
    p.get_by_text("Añadir un dato que no se ha detectado").click()
    previa = p.locator("#previa")
    previa.evaluate(
        """e => {
        const nodo = [...e.childNodes].find(n => n.nodeType === 3 && n.textContent.includes("Sello oficial"));
        const i = nodo.textContent.indexOf("Sello oficial");
        const r = document.createRange();
        r.setStart(nodo, i);
        r.setEnd(nodo, i + 13);
        getSelection().removeAllRanges();
        getSelection().addRange(r);
    }"""
    )
    p.get_by_role("button", name="Usar lo seleccionado en el texto").click()
    expect(p.get_by_label("Dato", exact=True)).to_have_value("Sello oficial")
    expect(p.get_by_label("Tipo de dato").last).to_be_focused()
    p.get_by_label("Dato", exact=True).focus()
    p.keyboard.press("Enter")
    expect(p.get_by_text("Dato «Sello oficial»", exact=False)).to_be_visible()
    # Dibujar una zona con el ratón sobre la firma.
    p.get_by_role("tab", name="Resultado").click()
    p.get_by_label("Zona en negro").check()
    lienzo = p.locator(".pagina-revision svg")
    p.locator(".pagina-revision img").scroll_into_view_if_needed()
    expect(p.locator(".pagina-revision img")).to_have_js_property("complete", True)
    lienzo.scroll_into_view_if_needed()
    caja = lienzo.bounding_box()
    x, y = caja["x"] + caja["width"] * 70 / 600, caja["y"] + caja["height"] * 350 / 800
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x + caja["width"] * 0.5, y + caja["height"] * 0.12, steps=5)
    p.mouse.up()
    expect(p.get_by_text("Zona en la página 1")).to_be_visible()
    assert p.evaluate("window.scrollY") > 0  # sin recargar: la vista sigue en la página
    expect(p.locator(".zona-dibujada")).to_have_count(1)
    revisar(p)
    p.get_by_role("button", name="Deshacer lo último").click()
    expect(p.locator(".zona-dibujada")).to_have_count(0)
    p.get_by_role("button", name="Rehacer").click()
    expect(p.locator(".zona-dibujada")).to_have_count(1)
    p.get_by_role("button", name="Confirmar y generar el resultado").click()
    procesar(cola.pop())
    expect(p.get_by_role("link", name="Descargar el resultado")).to_be_visible()
    d = Trabajo.objects.get().documentos.get()
    with pymupdf.open(stream=d.abrir(Contenido.Tipo.RESULTADO)) as doc:
        assert "Sello" not in doc[0].get_text()
