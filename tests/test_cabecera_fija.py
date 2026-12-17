"""Cabecera fija en las tablas largas (manual de estilos, §4.5): sigue a la vista al desplazar las filas, también
dentro del contenedor con desplazamiento horizontal, con zoom al 200 % y a 320 px de ancho."""

import pytest
from ayuda_web import entrar_en, menu, revisar
from django.contrib.auth import get_user_model
from playwright.sync_api import expect

from trabajos.models import Trabajo

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]

CSS = "nucleo/static/nucleo/estilo.css"


def posiciones(p) -> dict:
    return p.evaluate(
        """() => {
            const region = document.querySelector('.tabla');
            const th = region.querySelector('thead th'), td = region.querySelector('tbody td');
            return {
                region: region.getBoundingClientRect().top,
                th: th.getBoundingClientRect().top,
                td: td.getBoundingClientRect().top,
                desplazado: region.scrollTop,
                alto: region.clientHeight,
                total: region.scrollHeight,
            };
        }"""
    )


# Con zoom al 200 %, una ventana de 1280 × 900 se comporta como una de 640 × 450.
@pytest.mark.parametrize(("ancho", "alto"), [(1280, 600), (640, 450), (320, 640)])
def test_la_cabecera_sigue_a_la_vista(web, ancho, alto):
    p = web
    p.set_viewport_size({"width": ancho, "height": alto})
    entrar_en(p, "usuario")
    yo = get_user_model().objects.get(username="usuario")
    for _ in range(20):
        Trabajo.objects.create(propietario=yo, tipo="texto")
    menu(p, "Mis trabajos")
    region = p.get_by_role("region", name="20 trabajos")
    expect(region).to_be_visible()
    antes = posiciones(p)
    # La tabla no cabe: las filas se desplazan dentro de la región, que no pasa de tres cuartos de la ventana.
    assert antes["total"] > antes["alto"]
    assert antes["alto"] <= max(16 * 16, 0.75 * alto) + 1
    # Con el teclado, como lo haría quien no usa el ratón.
    region.focus()
    p.keyboard.press("End")
    p.wait_for_function("() => document.querySelector('.tabla').scrollTop > 100")
    despues = posiciones(p)
    region_arriba = p.evaluate("() => document.querySelector('.tabla').getBoundingClientRect().top")
    assert abs(despues["th"] - region_arriba) < 1, despues
    assert despues["td"] < despues["th"], "las filas pasan por debajo de la cabecera"
    revisar(p)


def test_borde_de_la_cabecera_en_colores_forzados_y_al_imprimir():
    with open(CSS, encoding="utf-8") as f:
        css = f.read()
    assert "position: sticky" in css
    assert "@media (forced-colors: active) { thead th { border-bottom" in css
    assert "@media print { .tabla { overflow: visible; max-height: none; } }" in css
