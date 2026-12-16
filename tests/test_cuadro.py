import uuid
from datetime import timedelta

import pytest
from ayuda_ldap import entrar
from ayuda_web import entrar_en, menu, revisar
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.utils import timezone
from playwright.sync_api import expect
from test_api import NOMBRE, api, crear_token, enviar, vaciar

from auditoria import cuadro
from catalogo.predefinidos import GRUPOS
from motor.deteccion import Deteccion
from motor.llm import Uso
from parametros.valores import guardar
from trabajos import modelo
from trabajos.models import Consumo
from trabajos.tareas import procesar

NOMBRES = {c: str(n) for _g, infotipos in GRUPOS for c, n in infotipos.items()}
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.fixture
def cola(monkeypatch):
    guardar("api", {"activa": True})

    def detectar(texto, configuracion, infotipos, avanzar):
        i = texto.find(NOMBRE)
        return ([Deteccion(i, i + len(NOMBRE), "PERSONA", origen="llm")] if i >= 0 else []), Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


def consumo(usuario, dias=0, estado="consumido", **cifras):
    c = Consumo.objects.create(
        usuario=usuario, trabajo=uuid.uuid4(), documento=uuid.uuid4(), estado=estado, **cifras
    )
    Consumo.objects.filter(pk=c.pk).update(fecha=timezone.now() - timedelta(days=dias))
    return c


@pytest.fixture
def datos():
    ana = get_user_model().objects.create(username="ana")
    luis = get_user_model().objects.create(username="luis")
    ana.groups.add(Group.objects.get_or_create(name="usuario")[0])
    comun = {"tipo": "lote", "procedimiento": "pseudonimizar", "modo": "tokenizar"}
    consumo(
        ana, paginas=3, segundos=10, tokens_entrada=100, tokens_salida=10, infotipos={"PERSONA": 2}, **comun
    )
    consumo(ana, paginas=2, segundos=30, infotipos={"PERSONA": 1, "DNI": 4}, **comun)
    consumo(luis, dias=3, paginas=1, segundos=20, tipo="texto", procedimiento="anonimizar", modo="enmascarar")
    consumo(luis, estado="anulado", error="verificacion_fallo", paginas=50)
    consumo(luis, estado="anulado", paginas=7)  # cancelado
    consumo(luis, dias=60, paginas=99)  # fuera del periodo por defecto
    return ana, luis


@pytest.mark.parametrize(
    ("quien", "estado"), [("usuario", 403), ("gestor", 403), ("admin", 200), ("auditor", 200)]
)
def test_quien_lo_ve(client, quien, estado):
    entrar(client, quien)
    assert client.get("/cuadro/").status_code == estado
    # El enlace está en el submenú de «Administración», que solo ve quien tiene acceso.
    assert ("Administración" in client.get("/").content.decode()) == (estado == 200)
    assert ("Cuadro de mando" in client.get("/cuadro/").content.decode()) == (estado == 200)


def test_cifras(datos):
    c = cuadro.cifras(timezone.now() - timedelta(days=30), None)
    t = c["total"]
    assert (t["documentos"], t["trabajos"], t["usuarios"], t["paginas"], t["tokens"]) == (3, 3, 2, 6, 110)
    assert (c["fallidos"], c["cancelados"], c["tasa_error"]) == (1, 1, 25.0)
    assert c["tiempos"]["mediana"] == 20 and c["tiempos"]["maximo"] == 30
    assert [
        (f["nombre"], f["valor"]) for f in {t: f for t, _c, f in c["desgloses"]}["Por procedimiento"]
    ] == [
        ("Pseudonimizar", 2),
        ("Anonimizar", 1),
    ]
    infotipos = {f["nombre"]: f["valor"] for f in c["desgloses"][3][2]}
    assert infotipos == {NOMBRES["PERSONA"]: 3, NOMBRES["DNI"]: 4}
    assert c["errores"][0]["codigo"] == "verificacion_fallo" and c["errores"][0]["mensaje"]
    assert sum(d["valor"] for d in c["por_dia"]) == 3
    # Por grupo: solo ana está en «usuario».
    assert cuadro.cifras(None, None, "usuario")["total"]["documentos"] == 2


def test_coincide_con_el_informe_de_consumo(client, datos):
    entrar(client, "auditor")
    desde = (timezone.localdate() - timedelta(days=7)).isoformat()
    informe = client.get(f"/auditoria/consumo/?desde={desde}").context["total"]
    cifras = client.get(f"/cuadro/?desde={desde}").context["total"]
    for clave in ("documentos", "trabajos", "paginas", "tokens"):
        assert (informe[clave] or 0) == cifras[clave], clave


def test_limites_proximos(datos):
    guardar("limites", {"activos": True, "usuario_paginas_dia": 5, "sistema_documentos_mes": 100})
    proximos = cuadro.cifras(None, None)["proximos"]
    assert [(p["quien"], p["parte"], p["agotado"]) for p in proximos] == [("ana", 100, True)]


def test_el_proceso_anota_lo_que_cuenta_el_cuadro(client, cola):
    _, valor = crear_token(client)
    enviar(api(valor), 2)
    vaciar(cola)
    filas = list(Consumo.objects.values("tipo", "procedimiento", "modo", "infotipos", "estado"))
    assert (
        filas
        == [
            {
                "tipo": "lote",
                "procedimiento": "pseudonimizar",
                "modo": "tokenizar",
                "infotipos": {"PERSONA": 1},
                "estado": "consumido",
            }
        ]
        * 2
    )


def test_sin_contenido(client, cola):
    _, valor = crear_token(client)
    enviar(api(valor), 1)
    vaciar(cola)
    entrar(client, "auditor")
    html = client.get("/cuadro/").content.decode()
    assert NOMBRE not in html and "secreto" not in html
    assert "<title>" in html  # cada barra explica su valor


@pytest.mark.parametrize("ancho", [1280, 320])
def test_con_navegador(web, ancho, datos):
    p = web
    p.set_viewport_size({"width": ancho, "height": 800})
    entrar_en(p, "auditor")
    menu(p, "Administración", "Cuadro de mando")
    expect(p.get_by_role("heading", level=1)).to_have_text("Cuadro de mando")
    expect(p.get_by_role("table", name="Por procedimiento")).to_be_visible()
    p.get_by_text("Ver como tabla").click()
    revisar(p)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.get_by_label("Grupo").select_option("usuario")
    p.get_by_role("button", name="Filtrar").click()
    expect(p.get_by_role("table", name="Por tipo de trabajo")).to_contain_text("Lote")
    revisar(p)
