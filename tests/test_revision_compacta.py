"""Pantalla de revisión compacta (#171): resultado y texto en pestañas, y la lista de datos al lado, con
buscador, filtro por tipo, orden, «Mostrar más» y marcas que siguen a las decisiones al momento."""

import json
import re

import pymupdf
import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, revisar
from django.core.files.uploadedfile import SimpleUploadedFile
from playwright.sync_api import expect

from motor.deteccion import Deteccion
from motor.llm import Uso
from trabajos import modelo, revision
from trabajos.models import Trabajo
from trabajos.tareas import procesar

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]

# 60 personas distintas y una ciudad que se repite: más de los 50 datos que se ven al principio.
NOMBRES = [f"Persona {chr(65 + i // 26)}{chr(97 + i % 26)}" for i in range(60)]
LINEAS = [f"{n} vive en Ciudad Zz." if i % 20 == 0 else f"Comparece {n}." for i, n in enumerate(NOMBRES)]


@pytest.fixture
def cola(monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


@pytest.fixture(autouse=True)
def detector(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        patrones = {"PERSONA": r"Persona [A-Z][a-z]", "LUGAR": r"Ciudad Zz"}
        return [
            Deteccion(m.start(), m.end(), i, origen="llm")
            for i, patron in patrones.items()
            if i in infotipos
            for m in re.finditer(patron, texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)


def pdf() -> bytes:
    doc = pymupdf.open()
    for inicio in range(0, len(LINEAS), 30):
        p = doc.new_page()
        for i, linea in enumerate(LINEAS[inicio : inicio + 30]):
            p.insert_text((72, 60 + 22 * i), linea, fontsize=11)
    return doc.tobytes()


def en_revision(client, cola):
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("e.pdf", pdf(), "application/pdf")})
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA", "LUGAR"], "revisar": "on"})
    procesar(cola.pop())
    return r["Location"].split("/")[2]


# --- Sin navegador


def test_las_marcas_llevan_su_dato():
    texto = "Ana y Luis. Ana."
    d = {
        "texto": texto,
        "hallazgos": [
            {"inicio": a, "fin": b, "infotipo": "PERSONA", "entidad": "e", "confianza": 1, "origen": "llm"}
            for a, b in [(0, 3), (6, 10), (12, 15)]
        ],
        "extra": {},
    }
    ana, luis = revision.grupos(d)
    assert ana.estado == "oculta"
    ana.decision, ana.elegidas = revision.ELEGIR, {"0-3"}
    luis.decision = revision.NINGUNA
    assert (ana.estado, luis.estado) == ("parte", "queda")
    datos = [p for p in revision.partes(d, [ana, luis], {"PERSONA": "Persona"}) if p.estado]
    assert [(p.texto, p.estado, p.clave, p.aparicion) for p in datos] == [
        ("Ana", "oculta", ana.clave, "0-3"),
        ("Luis", "queda", luis.clave, "6-10"),
        ("Ana", "queda", ana.clave, "12-15"),
    ]


def test_sin_javascript_esta_todo(client, cola):
    entrar(client, "usuario")
    pk = en_revision(client, cola)
    html = client.get(f"/trabajos/{pk}/revisar/").content.decode()
    # Los 61 datos están en el formulario, cada uno en su apartado plegado, por orden de aparición.
    assert html.count('<details class="dato"') == 61
    valores = re.findall(r'<summary><span class="valor">([^<]+)</span>', html)
    assert valores[:3] == ["Persona Aa", "Ciudad Zz", "Persona Ab"]
    # Los controles que necesitan JavaScript no se ven sin él.
    assert re.search(r'<div class="filtros-datos" hidden>', html)
    assert re.search(r'<div class="pestanas" role="tablist"[^>]*hidden>', html)
    # El resultado y el texto se ven los dos, cada uno con su título.
    assert '<h2 id="titulo-paginas">Resultado</h2>' in html and '<h2 id="titulo-previa">Texto</h2>' in html
    assert re.search(r'<span class="oculta" data-clave="\w+" data-aparicion="\d+-\d+">Persona Aa', html)
    # Lo que se acaba de usar sigue abierto.
    html = client.post(
        f"/trabajos/{pk}/revisar/",
        {"accion": "anadir_termino", "nuevo-texto": "", "nuevo-infotipo": "PERSONA"},
    ).content.decode()
    assert '<details class="bloque-revision" id="bloque-anadir" open>' in html


def abrir_revision(p, cola, tmp_path, ancho):
    p.set_viewport_size({"width": ancho, "height": 800})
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
    p.get_by_role("link", name="Revisar lo detectado").click()
    expect(p.locator(".pagina-revision img").first).to_have_js_property("complete", True)
    revisar(p)


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, cola, tmp_path, ancho):
    p = web
    abrir_revision(p, cola, tmp_path, ancho)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    datos = p.locator("#lista-datos > li:not([hidden])")
    estado = p.locator("#cuantos-datos")

    # Primero se ve el resultado. Las pestañas se cambian con las flechas.
    resultado, texto = p.get_by_role("tab", name="Resultado"), p.get_by_role("tab", name="Texto")
    expect(resultado).to_have_attribute("aria-selected", "true")
    expect(p.locator("#previa")).to_be_hidden()
    resultado.focus()
    p.keyboard.press("ArrowRight")
    expect(texto).to_be_focused()
    expect(p.locator("#previa")).to_be_visible()
    expect(p.locator(".pagina-revision").first).to_be_hidden()
    p.keyboard.press("ArrowLeft")
    expect(resultado).to_have_attribute("aria-selected", "true")

    # Se ven 50 datos y, con «Mostrar más», el resto.
    expect(datos).to_have_count(50)
    expect(estado).to_have_text("Se muestran 50 de 61.")
    p.get_by_role("button", name="Mostrar más").click()
    expect(datos).to_have_count(61)
    expect(p.get_by_role("button", name="Mostrar más")).to_be_hidden()
    expect(datos.nth(50).locator("summary")).to_be_focused()

    # Buscar, sin distinguir mayúsculas ni tildes, y filtrar por tipo.
    p.get_by_label("Buscar").fill("persona b")
    expect(datos).to_have_count(26)
    expect(estado).to_have_text("Se muestran 26 de 26.")
    p.get_by_label("Buscar").press("Enter")  # no envía el formulario
    p.get_by_label("Buscar").fill("nadie")
    expect(estado).to_have_text("Ningún dato coincide con la búsqueda.")
    p.get_by_label("Buscar").fill("")
    p.get_by_label("Tipo", exact=True).select_option(label="Municipios y otros lugares (1)")
    expect(datos).to_have_count(1)
    expect(datos.first.locator(".valor")).to_have_text("Ciudad Zz")

    # Ordenar: los más repetidos primero. Se recuerda en el navegador.
    p.get_by_label("Tipo", exact=True).select_option(label="Todos")
    p.get_by_label("Orden").select_option(label="Más repetidos primero")
    expect(datos.first.locator(".valor")).to_have_text("Ciudad Zz")
    expect(datos.first.locator(".resumen-dato")).to_contain_text("3 veces")

    # Al no ocultar un dato, sus marcas cambian al momento y se resaltan.
    ciudad = datos.first
    ciudad.locator("summary").click()
    ciudad.get_by_label("No ocultarlo", exact=False).check()
    expect(ciudad.locator(".estado-dato")).to_have_text("se deja")
    clave = ciudad.get_attribute("data-clave")
    marcas = p.locator(f'svg rect[data-clave="{clave}"]')
    expect(marcas).to_have_count(3)
    for i in range(3):
        expect(marcas.nth(i)).to_have_class(re.compile(r"\bzona-queda\b"))
        expect(marcas.nth(i)).to_have_class(re.compile(r"\bresaltada\b"))
    expect(p.locator("#previa .queda")).to_have_count(3)
    expect(p.locator("#previa .queda").first).to_have_text("Ciudad Zz[se deja]")
    # Y si cambia de tipo, también.
    ciudad.get_by_label("Ocultarlo siempre").check()
    ciudad.get_by_label("Tipo de dato").select_option(label="Nombres y apellidos")
    expect(p.locator("#previa .oculta").filter(has_text="Ciudad Zz").first).to_have_text(
        "Ciudad Zz[se oculta: Nombres y apellidos]"
    )
    expect(ciudad.locator(".estado-dato")).to_have_text("se oculta")
    expect(p.get_by_label("Tipo", exact=True).locator("option", has_text="Nombres y apellidos")).to_have_text(
        "Nombres y apellidos (61)"
    )
    revisar(p)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # Desde la ventana de una marca de la página se abre su dato en la lista, aunque el filtro lo esconda.
    p.get_by_label("Buscar").fill("persona aa")
    marca = p.locator("svg rect[data-aparicion]").nth(5)
    clave = marca.get_attribute("data-clave")
    marca.scroll_into_view_if_needed()
    marca.click()
    p.get_by_role("dialog").get_by_role("button", name="Ver en la lista").click()
    expect(p.get_by_role("dialog")).to_be_hidden()
    elegido = p.locator(f'#lista-datos > li[data-clave="{clave}"]')
    expect(elegido.locator("details")).to_have_attribute("open", "")
    expect(elegido.locator("summary")).to_be_focused()
    expect(p.get_by_label("Buscar")).to_have_value("")
    expect(p.locator(".zona-nueva")).to_have_count(0)  # no ha dibujado una zona

    # Tras la vista previa sigue todo como estaba: pestaña, orden y datos abiertos.
    texto.click()
    p.get_by_role("button", name="Vista previa", exact=True).click()
    expect(p.get_by_role("tab", name="Texto")).to_have_attribute("aria-selected", "true")
    expect(p.get_by_label("Orden")).to_have_value("veces")
    expect(p.locator(f'#lista-datos > li[data-clave="{clave}"] details')).to_have_attribute("open", "")
    expect(p.locator("#previa .oculta").filter(has_text="Ciudad Zz").first).to_have_text(
        "Ciudad Zz[se oculta: Nombres y apellidos]"
    )
    revisar(p)


@pytest.mark.parametrize("ancho", [1280, 320])
def test_ventana_de_una_marca(web, cola, tmp_path, ancho):
    """Fase 2a: al pinchar una marca se decide desde una ventana, sin ir a la lista."""
    p = web
    abrir_revision(p, cola, tmp_path, ancho)
    ventana = p.get_by_role("dialog")
    ciudad = p.locator("#lista-datos > li").filter(
        has=p.locator(".valor", has_text=re.compile("^Ciudad Zz$"))
    )
    clave = ciudad.get_attribute("data-clave")
    marcas = p.locator(f'svg rect[data-clave="{clave}"]')
    expect(p.get_by_label("Seleccionar", exact=True)).to_be_checked()

    # La ventana: el dato, cuántas veces aparece, si se oculta y su contexto.
    marcas.nth(1).scroll_into_view_if_needed()
    marcas.nth(1).click()
    expect(ventana).to_be_visible()
    expect(ventana).to_be_focused()
    expect(ventana.get_by_role("heading")).to_have_text("Ciudad Zz")
    expect(ventana.get_by_role("status")).to_have_text("3 veces · Esta aparición se oculta.")
    expect(ventana.locator(".ventana-contexto")).to_contain_text("Persona Au vive en Ciudad Zz")
    expect(ventana.get_by_label("Tipo de dato")).to_have_value("LUGAR")
    revisar(p)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # No ocultar solo esta: pasa a «Elegir dónde se oculta», con las demás ocultas.
    ventana.get_by_role("button", name="No ocultar esta aparición").click()
    expect(ventana.get_by_role("status")).to_have_text("3 veces · Esta aparición se deja a la vista.")
    expect(marcas.nth(1)).to_have_class(re.compile(r"\bzona-queda\b"))
    expect(marcas.nth(0)).to_have_class(re.compile(r"\bzona-oculta\b"))
    expect(ciudad.locator(".estado-dato")).to_have_text("se oculta en parte")
    expect(p.locator(f"#grupo-{clave}-elegir")).to_be_checked()
    expect(ventana.locator(".ventana-acciones button").first).to_be_focused()
    # Y volver a ocultarla: todas ocultas otra vez.
    ventana.get_by_role("button", name="Ocultar esta aparición").click()
    expect(p.locator(f"#grupo-{clave}-todas")).to_be_checked()
    expect(ciudad.locator(".estado-dato")).to_have_text("se oculta")
    # En ninguna, y cambiar el tipo desde la ventana.
    ventana.get_by_role("button", name="No ocultarlo en ninguna").click()
    for i in range(3):
        expect(marcas.nth(i)).to_have_class(re.compile(r"\bzona-queda\b"))
    ventana.get_by_label("Tipo de dato").select_option(label="Nombres y apellidos")
    expect(ciudad.locator(".tipo")).to_have_text("Nombres y apellidos")
    # Escape la cierra y el foco vuelve a la herramienta.
    p.keyboard.press("Escape")
    expect(ventana).to_be_hidden()
    expect(p.get_by_label("Seleccionar", exact=True)).to_be_focused()

    # Un dato que aparece una vez: un solo botón.
    persona = p.locator("svg rect[data-clave]").first
    persona.click()
    expect(ventana.get_by_role("status")).to_have_text("1 vez · Esta aparición se oculta.")
    expect(ventana.get_by_role("button", name="No ocultar esta aparición")).to_have_count(0)
    ventana.get_by_role("button", name="No ocultarlo", exact=True).click()
    expect(persona).to_have_class(re.compile(r"\bzona-queda\b"))
    # Un clic fuera la cierra.
    p.get_by_role("heading", level=1).click()
    expect(ventana).to_be_hidden()

    # También desde el texto.
    p.get_by_role("tab", name="Texto").click()
    p.locator(f'#previa [data-clave="{clave}"]').first.click()
    expect(ventana.get_by_role("heading")).to_have_text("Ciudad Zz")
    p.keyboard.press("Escape")

    # Con «Zona en negro», un clic en una marca no abre la ventana.
    p.get_by_role("tab", name="Resultado").click()
    p.get_by_label("Zona en negro").check()
    marcas.first.click()
    expect(ventana).to_be_hidden()

    # Lo decidido en la ventana es lo que se envía.
    p.get_by_role("button", name="Vista previa", exact=True).click()
    expect(p.locator(f"#grupo-{clave}-ninguna")).to_be_checked()
    expect(p.locator(f"#infotipo-{clave}")).to_have_value("PERSONA")
    expect(p.get_by_label("Zona en negro")).to_be_checked()  # se recuerda la herramienta
    revisar(p)


# --- Fase 2b: seleccionar texto y añadirlo solo ahí o en todas, sin recargar la página


def test_una_aparicion_anadida():
    texto = "Firma: Expediente Azul. Expediente Azul otra vez."
    d = {"texto": texto, "hallazgos": [], "extra": {}}
    assert revision.aparicion_valida(texto, 6, 22) == (7, 22)  # sin los espacios de los extremos
    assert revision.aparicion_valida(texto, 7, 7) is None
    assert revision.aparicion_valida(texto, 7, len(texto) + 1) is None
    assert revision.aparicion_valida(texto, True, 9) is None
    assert revision.aparicion_valida("x" * 300, 0, 201) is None
    valido = {"tipo": "aparicion", "inicio": 7, "fin": 22, "infotipo": "PERSONA"}
    basura = [valido | {"infotipo": "OTRO"}, valido | {"fin": "22"}, valido | {"inicio": 30, "fin": 10}]
    assert revision.leer_anadidos(json.dumps([valido, *basura]), d, {"PERSONA": "Persona"}) == [valido]
    (h,) = revision.con_anadidos(d, [valido])["hallazgos"]
    assert (texto[h["inicio"] : h["fin"]], h["origen"], h["entidad"]) == (
        "Expediente Azul",
        "manual",
        "manual:expediente azul",
    )
    (g,) = revision.grupos(revision.con_anadidos(d, [valido]))
    assert len(g.apariciones) == 1  # solo esa, no la segunda


def test_las_palabras_de_una_pagina(client, cola):
    entrar(client, "usuario")
    pk = en_revision(client, cola)
    r = client.get(f"/trabajos/{pk}/revisar/1.json")
    assert r.status_code == 200 and r["Cache-Control"] == "private, no-store"
    palabras = r.json()["palabras"]
    d = revision.detecciones(Trabajo.objects.get(pk=pk).documentos.get())
    textos = [d["texto"][a:b] for a, b, *_caja in palabras]
    assert textos[:4] == [
        "Comparece",
        "Persona",
        "Be",
        "Comparece",
    ]  # la segunda página empieza en la 31.ª línea
    assert all(w > 0 and h > 0 for *_tramo, x, y, w, h in palabras)
    assert client.get(f"/trabajos/{pk}/revisar/2.json").status_code == 404
    client.post("/salir/")
    entrar(client, "gestor")  # otra persona
    assert client.get(f"/trabajos/{pk}/revisar/0.json").status_code == 404


def test_anadir_una_aparicion(client, cola):
    entrar(client, "usuario")
    pk = en_revision(client, cola)
    d = revision.detecciones(Trabajo.objects.get(pk=pk).documentos.get())
    inicio = d["texto"].index("Comparece")
    url = f"/trabajos/{pk}/revisar/"
    datos = {
        "accion": "anadir_aparicion",
        "nuevo-inicio": inicio,
        "nuevo-fin": inicio + 9,
        "nuevo-infotipo": "PERSONA",
    }
    html = client.post(url, datos).content.decode()
    assert "Dato «Comparece», solo donde se seleccionó: Nombres y apellidos" in html
    assert 'data-anuncio="Dato añadido."' in html
    assert html.count("<mark") == 0 and html.count('class="oculta" data-clave') == 64
    html = client.post(url, datos | {"nuevo-fin": "x"}).content.decode()
    assert "Selecciona el dato" in html


def test_seleccionar_texto_sin_recargar(web, cola, tmp_path):
    p = web
    abrir_revision(p, cola, tmp_path, 1280)
    ventana = p.get_by_role("dialog")
    imagenes = []
    p.on("request", lambda r: imagenes.append(r.url) if r.url.endswith(".png") else None)
    p.evaluate("window.sinRecargar = true")

    # Sobre la página: arrastrar de un extremo al otro de «Comparece», en la segunda línea.
    p.get_by_label("Seleccionar texto").check()
    svg = p.locator("svg[data-pagina]").first
    svg.scroll_into_view_if_needed()
    palabras = p.evaluate("u => fetch(u).then(r => r.json())", svg.get_attribute("data-palabras"))["palabras"]
    _a, _b, x, y, ancho, alto = palabras[6]  # tras «Persona Aa vive en Ciudad Zz»
    caja = svg.bounding_box()
    escala = caja["width"] / p.evaluate("s => s.viewBox.baseVal.width", svg.element_handle())
    fila = caja["y"] + (y + alto / 2) * escala
    p.mouse.move(caja["x"] + (x + 1) * escala, fila)
    p.mouse.down()
    p.mouse.move(caja["x"] + (x + ancho - 1) * escala, fila, steps=4)
    p.mouse.up()
    expect(ventana.get_by_role("heading")).to_have_text("«Comparece»")
    expect(ventana.get_by_role("status")).to_have_text(
        "Aparece 57 veces en el documento como palabras completas."
    )
    expect(ventana.locator(".ventana-contexto strong")).to_have_text("Comparece")
    expect(p.locator(".seleccion-texto rect")).to_have_count(1)
    revisar(p)
    ventana.get_by_label("Tipo de dato").select_option(label="Nombres y apellidos")
    ventana.get_by_role("button", name="Añadir solo esta aparición").click()
    expect(p.get_by_text("Dato «Comparece», solo donde se seleccionó: Nombres y apellidos")).to_be_visible()
    expect(p.get_by_role("heading", name="62 datos")).to_be_visible()
    comparece = p.locator("#lista-datos > li").filter(
        has=p.locator(".valor", has_text=re.compile("^Comparece$"))
    )
    expect(comparece.locator(".resumen-dato")).to_contain_text("1 vez")
    expect(p.locator("#titulo-anadidos")).to_be_focused()
    expect(p.get_by_label("Seleccionar texto")).to_be_checked()  # la herramienta sigue elegida
    assert (
        p.evaluate("window.sinRecargar") and not imagenes
    )  # ni la página ni sus imágenes se han vuelto a pedir

    # En el texto: seleccionar «vive en» y añadirlo en todas.
    p.get_by_role("tab", name="Texto").click()
    p.locator("#previa").evaluate(
        """e => {
        const nodo = [...e.childNodes].find(n => n.nodeType === 3 && n.textContent.includes("vive en"));
        const i = nodo.textContent.indexOf("vive en");
        const r = document.createRange();
        r.setStart(nodo, i + 1);  // a media palabra: se amplía a palabras completas
        r.setEnd(nodo, i + 6);
        getSelection().removeAllRanges();
        getSelection().addRange(r);
    }"""
    )
    p.locator("#previa").dispatch_event("mouseup")
    expect(ventana.get_by_role("heading")).to_have_text("«vive en»")
    expect(ventana.get_by_role("status")).to_have_text(
        "Aparece 3 veces en el documento como palabras completas."
    )
    ventana.get_by_role("button", name="Añadir en todas (3)").click()
    expect(p.get_by_text("Dato «vive en»: Nombres y apellidos")).to_be_visible()
    expect(p.get_by_role("tab", name="Texto")).to_have_attribute("aria-selected", "true")
    expect(p.locator("#previa .oculta").filter(has_text="vive en")).to_have_count(3)

    # Deshacer, también sin recargar, y el foco sigue en el botón.
    p.get_by_role("button", name="Deshacer lo último").click()
    expect(p.get_by_text("Dato «vive en»")).to_have_count(0)
    expect(p.get_by_role("button", name="Deshacer lo último")).to_be_focused()
    # Cancelar cierra la ventana sin añadir nada.
    p.locator("#previa").evaluate(
        """e => {
        const nodo = [...e.childNodes].find(n => n.nodeType === 3 && n.textContent.includes("vive en"));
        const r = document.createRange();
        r.selectNodeContents(nodo);
        getSelection().removeAllRanges();
        getSelection().addRange(r);
    }"""
    )
    p.locator("#previa").dispatch_event("mouseup")
    ventana.get_by_role("button", name="Cancelar").click()
    expect(ventana).to_be_hidden()
    assert p.evaluate("window.sinRecargar") and not imagenes
    revisar(p)

    # Lo añadido se envía al confirmar.
    p.get_by_role("button", name="Confirmar y generar el resultado").click()
    expect(p.get_by_role("progressbar")).to_be_visible()
