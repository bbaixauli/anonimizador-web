"""Pruebas con un navegador real. Las fixtures están en `conftest.py`."""

from pathlib import Path

from playwright.sync_api import expect

AXE = (Path(__file__).parent / "recursos/axe-4.14.1.min.js").read_text(encoding="utf-8")
NIVELES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"]


def entrar_en(web, usuario):
    web.ir("/acceso/")
    web.get_by_label("Nombre de usuario").fill(usuario)
    web.get_by_label("Contraseña").fill("desarrollo")
    web.keyboard.press("Enter")
    expect(web.get_by_role("heading", level=1)).to_have_text("Anonimizador")


def menu(web, *opciones):
    """Sigue las opciones del menú principal y, después, las de la página (los submenús). En una pantalla
    estrecha, primero abre el menú con el botón «Menú», que debe indicar si está abierto."""
    boton = web.get_by_role("button", name="Menú")
    if boton.is_visible():
        expect(boton).to_have_attribute("aria-expanded", "false")
        boton.click()
        expect(boton).to_have_attribute("aria-expanded", "true")
    web.get_by_role("navigation", name="Principal").get_by_role("link", name=opciones[0]).click()
    for opcion in opciones[1:]:
        web.get_by_role("main").get_by_role("link", name=opcion).click()


HTMX_OCUPADO = ".htmx-request, .htmx-swapping, .htmx-settling, .htmx-added"


def revisar(page):
    # Sin animaciones: axe podría medir el contraste a medio cambiar el color de un botón.
    page.emulate_media(reduced_motion="reduce")
    # Mientras HTMX cambia la página, axe puede ver a la vez la parte nueva y la antigua.
    # Se pregunta desde aquí: `wait_for_function` evalúa texto en la página, y la política de contenido lo impide.
    for _ in range(100):
        if page.evaluate("s => !document.querySelector(s)", HTMX_OCUPADO):
            break
        page.wait_for_timeout(50)
    page.evaluate(AXE)  # por el protocolo de depuración: la política de contenido no lo bloquea
    r = page.evaluate("n => axe.run({runOnly: {type: 'tag', values: n}})", NIVELES)
    infracciones = [(v["id"], [n["html"] for n in v["nodes"]]) for v in r["violations"]]
    assert not infracciones, infracciones
