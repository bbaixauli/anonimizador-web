import os
import subprocess
import sys

import pytest
import redis
from django.core.management import call_command

from configuracion.celery import app


@pytest.mark.django_db  # la apariencia se lee de la configuración
def test_pagina_de_acceso(client):
    r = client.get("/acceso/", secure=True)
    assert r.status_code == 200
    assert '<html lang="es">' in r.content.decode()


def test_fuera_de_desarrollo_se_exige_https(client, settings):
    settings.SECURE_SSL_REDIRECT = True
    r = client.get("/")
    assert r.status_code == 301 and r["Location"].startswith("https://")


@pytest.mark.django_db
def test_salud_con_los_servicios_disponibles(client, monkeypatch, settings):
    settings.SECURE_SSL_REDIRECT = True
    monkeypatch.setattr(redis.Redis, "ping", lambda self: True)
    r = client.get("/salud/")  # sin HTTPS: se consulta desde dentro del contenedor
    assert r.status_code == 200 and r.json() == {"estado": "correcto"}


@pytest.mark.django_db
def test_salud_sin_redis_no_da_detalles(client, settings):
    settings.REDIS_URL = "redis://localhost:1/0"
    r = client.get("/salud/")
    assert r.status_code == 503 and r.json() == {"estado": "error"}


@pytest.mark.django_db
def test_no_faltan_migraciones():
    call_command("makemigrations", check=True, dry_run=True, verbosity=0)


def test_la_aplicacion_no_arranca_sin_clave_secreta():
    entorno = {k: v for k, v in os.environ.items() if k != "CLAVE_SECRETA"}
    r = subprocess.run(
        [sys.executable, "-c", "import configuracion.ajustes"],
        env=entorno,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode and "CLAVE_SECRETA" in r.stderr


def test_celery_no_guarda_resultados_en_redis():
    assert app.conf.task_ignore_result and app.conf.result_backend is None
