"""Métricas comunes a todos los procesos, guardadas en Redis."""

import pytest
import redis

from nucleo import contadores, estado
from trabajos import tiempos


@pytest.fixture(autouse=True)
def redis_vacio():
    """Los tests usan una base de datos de Redis propia (ver `configuracion.pruebas`), que se vacía."""
    conexion = contadores.conexion()
    assert conexion.connection_pool.connection_kwargs["db"] == 15
    conexion.flushdb()
    yield
    conexion.flushdb()


@pytest.fixture
def sin_redis(monkeypatch):
    caida = redis.Redis(port=1, socket_connect_timeout=0.2)
    monkeypatch.setattr(contadores, "conexion", lambda: caida)


# --- Contadores


def test_los_contadores_se_suman_entre_llamadas():
    contadores.medir("fases", "ocr", 1.5)
    contadores.medir("fases", "ocr", 2.0)
    contadores.contar("validacion", "rechazo:virus")
    assert contadores.leer("fases") == {"ocr:segundos": 3.5, "ocr:n": 2}
    assert contadores.leer("validacion") == {"rechazo:virus": 1}


def test_sin_redis_los_contadores_no_fallan(sin_redis):
    contadores.medir("fases", "ocr", 1)
    assert contadores.leer("fases") == {}


def test_las_fases_se_publican_con_el_total():
    tiempos.publicar({"modelo": 2.0, "verificar": 1.0}, 4.0)
    assert contadores.leer("fases") == {
        "modelo:segundos": 2.0,
        "modelo:n": 1,
        "verificar:segundos": 1.0,
        "verificar:n": 1,
        "total:segundos": 4.0,
        "total:n": 1,
    }


# --- Métricas


@pytest.mark.django_db
def test_las_metricas_incluyen_las_comunes():
    contadores.medir("cola", "espera", 4)
    tiempos.publicar({"ocr": 3.0}, 5.0)
    contadores.sumar("modelo", {"deteccion:limitada:n": 2, "deteccion:limitada:segundos": 0.5})
    contadores.medir("validacion", "validar", 1.25)
    contadores.contar("validacion", "rechazo:virus")
    texto = estado.metricas()
    for linea in (
        "anonimizador_cola_espera_segundos_sum 4.0",
        "anonimizador_cola_espera_segundos_count 1",
        'anonimizador_fase_segundos_sum{fase="ocr"} 3.0',
        'anonimizador_fase_segundos_count{fase="total"} 1',
        'anonimizador_modelo_peticiones_total{resultado="limitada",uso="deteccion"} 2',
        "anonimizador_validacion_segundos_sum 1.25",
        'anonimizador_ficheros_rechazados_total{motivo="virus"} 1',
        'anonimizador_cola_mensajes{cola="entrada"} 0',
        "anonimizador_modelo_peticiones_en_curso 0",
    ):
        assert linea in texto.splitlines(), linea
