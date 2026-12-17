import csv
import io
import time
from datetime import timedelta

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone
from playwright.sync_api import expect

from auditoria.models import Registro
from trabajos.models import Consumo

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


def registro(usuario="ana", operacion="entrar", resultado="correcto", dias=0, **detalle):
    r = Registro.objects.create(usuario=usuario, operacion=operacion, resultado=resultado, detalle=detalle)
    if dias:
        Registro.objects.filter(pk=r.pk).update(fecha=timezone.now() - timedelta(days=dias))
    return r


def leer_csv(r) -> list[list[str]]:
    return list(csv.reader(io.StringIO(b"".join(r.streaming_content).decode("utf-8-sig")), delimiter=";"))


@pytest.mark.parametrize("quien", ["usuario", "gestor", "admin"])
def test_solo_los_roles_autorizados(client, quien):
    entrar(client, quien)
    assert client.get("/auditoria/").status_code == 403
    assert client.get("/auditoria/consumo/").status_code == 403
    assert client.get("/auditoria/?formato=csv").status_code == 403


def test_filtros_y_vista_por_usuario(client):
    registro("ana", dias=10)
    registro("ana", "descargar_resultado")
    registro("luis", "entrar", "rechazado")
    entrar(client, "auditor")
    html = client.get("/auditoria/?usuario=luis").content.decode()
    assert '<a href="?usuario=luis">luis</a>' in html and '<a href="?usuario=ana">' not in html
    filas = leer_csv(client.get("/auditoria/?usuario=ana&formato=csv"))
    assert [f[1] for f in filas[1:]] == ["ana", "ana"]
    filas = leer_csv(client.get("/auditoria/?resultado=rechazado&formato=csv"))
    assert [(f[1], f[4]) for f in filas[1:]] == [("luis", "Rechazado")]
    hoy = timezone.localdate()
    filas = leer_csv(
        client.get(f"/auditoria/?usuario=ana&desde={hoy - timedelta(days=1)}&hasta={hoy}&formato=csv")
    )
    assert [f[3] for f in filas[1:]] == ["Descargar un resultado"]
    html = client.get("/auditoria/?operacion=descargar_resultado").content.decode()
    assert "Resumen de lo filtrado" in html and '<a href="?usuario=ana">ana</a>' in html
    r = client.get(f"/auditoria/?desde={hoy}&hasta={hoy - timedelta(days=1)}")
    assert "No puede ser anterior" in r.content.decode()


def test_las_consultas_y_exportaciones_se_auditan(client):
    entrar(client, "auditor")
    Registro.objects.all().delete()
    client.get("/auditoria/")
    leer_csv(client.get("/auditoria/?formato=csv"))
    client.get("/auditoria/consumo/")
    vistas = [(r.operacion, r.detalle.get("vista")) for r in Registro.objects.order_by("pk")]
    assert vistas == [
        ("consultar_auditoria", "auditoria"),
        ("exportar_auditoria", "auditoria"),
        ("consultar_auditoria", "consumo"),
    ]


def test_el_csv_evita_las_formulas(client):
    registro("=HYPERLINK(1)", motivo="+suma")
    entrar(client, "auditor")
    filas = leer_csv(client.get("/auditoria/?operacion=entrar&formato=csv"))
    fila = next(f for f in filas if "HYPERLINK" in f[1])
    assert fila[1] == "'=HYPERLINK(1)" and fila[6] == "motivo: +suma"


def test_paginas_y_orden(client):
    for i in range(120):
        registro(f"u{i:03d}", "descargar_resultado")
    entrar(client, "auditor")
    html = client.get("/auditoria/?operacion=descargar_resultado").content.decode()
    assert "u119" in html and "u095" in html and "u094" not in html
    assert "Mostrando 1–25 de 120" in html
    assert 'aria-sort="descending"' in html  # por fecha, de la más reciente a la más antigua
    html = client.get("/auditoria/?operacion=descargar_resultado&pagina=2").content.decode()
    assert "u094" in html and "u070" in html and "u069" not in html
    html = client.get("/auditoria/?operacion=descargar_resultado&orden=usuario&tamano=10").content.decode()
    assert "u000" in html and "u009" in html and "u010" not in html and "Mostrando 1–10 de 120" in html
    # Los enlaces conservan el filtro, el orden y el tamaño.
    assert 'href="?operacion=descargar_resultado&amp;orden=usuario&amp;tamano=10&amp;pagina=2"' in html


def test_responde_con_fluidez_con_un_ano_de_datos(client):
    with connection.cursor() as c:
        c.execute(
            """INSERT INTO auditoria_registro (fecha, usuario, operacion, resultado, detalle)
            SELECT now() - make_interval(mins => n), 'u' || (n % 300), 'descargar_resultado', 'correcto', '{}'
            FROM generate_series(1, 365000) AS n"""
        )
        c.execute("ANALYZE auditoria_registro")
    entrar(client, "auditor")
    for url in (
        "/auditoria/",
        "/auditoria/?usuario=u7",
        "/auditoria/?operacion=descargar_resultado&pagina=500",
        "/auditoria/?orden=usuario",
        "/auditoria/?orden=-resultado&tamano=100",
        f"/auditoria/?usuario=u7&desde={timezone.localdate() - timedelta(days=365)}",
    ):
        inicio = time.monotonic()
        assert client.get(url).status_code == 200
        assert time.monotonic() - inicio < 2, url


def test_informe_de_consumo(client):
    ana = get_user_model().objects.create(username="ana")
    luis = get_user_model().objects.create(username="luis")

    def consumo(usuario, dias=0, estado="consumido", **cifras):
        c = Consumo.objects.create(
            usuario=usuario, trabajo=_uuid(), documento=_uuid(), estado=estado, **cifras
        )
        Consumo.objects.filter(pk=c.pk).update(fecha=timezone.now() - timedelta(days=dias))

    consumo(ana, paginas=3, tokens_entrada=100, tokens_salida=10, segundos=7200)
    consumo(ana, paginas=2)
    consumo(ana, estado="anulado", paginas=50)  # no cuenta
    consumo(luis, dias=40, paginas=9)
    entrar(client, "auditor")
    html = client.get("/auditoria/consumo/").content.decode()
    assert '<td class="numero">110</td>' in html and "2,00" in html
    desde = timezone.localdate() - timedelta(days=7)
    filas = leer_csv(client.get(f"/auditoria/consumo/?desde={desde}&formato=csv"))
    assert filas[1][:4] == ["ana", "2", "2", "5"] and filas[-1][:4] == ["Total", "2", "2", "5"]
    assert len(filas) == 3  # luis queda fuera del periodo


def _uuid():
    import uuid

    return uuid.uuid4()


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, ancho):
    registro("ana", "descargar_resultado", trabajo=None)
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})
    entrar_en(p, "auditor")
    menu(p, "Administración")
    expect(p.get_by_role("heading", level=1)).to_have_text("Auditoría")
    p.get_by_label("Usuario").fill("ana")
    p.get_by_role("button", name="Filtrar").click()
    expect(p.get_by_role("table", name="Resumen de lo filtrado")).to_be_visible()
    revisar(p)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.get_by_role("link", name="Informe de consumo por periodo").click()
    expect(p.get_by_role("heading", level=1)).to_have_text("Informe de consumo")
    revisar(p)
