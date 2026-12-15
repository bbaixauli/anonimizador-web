import time
import uuid

import pytest
from django.core.cache import cache

from nucleo import estado
from trabajos.models import Consumo, Documento, Trabajo
from trabajos.tareas import recuperar

pytestmark = pytest.mark.django_db

CABECERA = {"Authorization": "Bearer supervisa"}


@pytest.fixture(autouse=True)
def token(settings):
    settings.TOKEN_SUPERVISION = "supervisa"
    settings.LITELLM_BASE_URL = ""
    cache.clear()


def test_sin_token_no_responden(client, settings):
    for url in ("/salud/servicios/", "/metricas/"):
        assert client.get(url).status_code == 404
        assert client.get(url, headers={"Authorization": "Bearer otro"}).status_code == 404
    settings.TOKEN_SUPERVISION = ""
    assert client.get("/metricas/", headers={"Authorization": "Bearer "}).status_code == 404


def test_servicios(client, settings):
    r = client.get("/salud/servicios/", headers=CABECERA)
    # Sin latido de las tareas ni modelo configurado.
    assert r.status_code == 503
    componentes = r.json()["componentes"]
    assert componentes["base_de_datos"] and componentes["redis"] is not None
    assert not componentes["tareas"] and not componentes["modelo"] and "antivirus" not in componentes
    recuperar()
    assert client.get("/salud/servicios/", headers=CABECERA).json()["componentes"]["tareas"]
    cache.set(estado.LATIDO, time.time() - estado.SIN_LATIDO - 1, None)
    assert not client.get("/salud/servicios/", headers=CABECERA).json()["componentes"]["tareas"]
    settings.CLAMAV = "127.0.0.1:1"
    assert client.get("/salud/servicios/", headers=CABECERA).json()["componentes"]["antivirus"] is False


def test_metricas(client, django_user_model):
    u = django_user_model.objects.create(username="ana")
    t = Trabajo.objects.create(propietario=u, tipo=Trabajo.Tipo.LOTE, estado=Trabajo.Estado.EN_COLA)
    Documento.objects.create(trabajo=t, orden=1)
    for estado_, error in (("consumido", ""), ("consumido", ""), ("anulado", "verificacion_fallo")):
        Consumo.objects.create(
            usuario=u,
            trabajo=t.pk,
            documento=uuid.uuid4(),
            estado=estado_,
            error=error,
            paginas=2,
        )
    r = client.get("/metricas/", headers=CABECERA)
    assert r["Content-Type"].startswith("text/plain")
    texto = r.content.decode()
    assert 'anonimizador_documentos_pendientes{estado="en_cola"} 1' in texto
    assert "anonimizador_trabajos_activos 1" in texto
    assert "anonimizador_documentos_terminados_total 2" in texto
    assert "anonimizador_paginas_total 4" in texto
    assert 'anonimizador_documentos_fallidos_total{error="verificacion_fallo"} 1' in texto
    assert 'anonimizador_componente_correcto{componente="base_de_datos"} 1' in texto
    assert "ana" not in texto
