"""Límite global de peticiones simultáneas al modelo y métricas de cada petición."""

import threading
import time

import httpx
import pytest
import redis

from motor.llm import ErrorLLM, Modelo, Uso
from nucleo import contadores, semaforo
from trabajos import modelo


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


# --- Semáforo


def test_el_semaforo_no_deja_pasar_mas_de_los_puestos():
    dentro, maximo, cerrojo = [0], [0], threading.Lock()

    def trabajar():
        with semaforo.puesto("prueba", 2, plazo=30, espera=30):
            with cerrojo:
                dentro[0] += 1
                maximo[0] = max(maximo[0], dentro[0])
            time.sleep(0.1)
            with cerrojo:
                dentro[0] -= 1

    hilos = [threading.Thread(target=trabajar) for _ in range(6)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert maximo[0] == 2 and semaforo.ocupados("prueba") == 0


def test_el_semaforo_sin_maximo_no_limita():
    with semaforo.puesto("prueba", 0, plazo=1, espera=0) as esperado:
        assert esperado == 0 and semaforo.ocupados("prueba") == 0


def test_sin_puesto_libre_a_tiempo_se_avisa():
    with (
        semaforo.puesto("prueba", 1, plazo=30, espera=1),
        pytest.raises(semaforo.SinPuesto),
        semaforo.puesto("prueba", 1, plazo=30, espera=0.2),
    ):
        pass


def test_un_puesto_abandonado_vence_solo():
    puesto = semaforo.puesto("prueba", 1, plazo=0.3, espera=1)
    puesto.__enter__()  # como un proceso que muere sin devolverlo
    with semaforo.puesto("prueba", 1, plazo=30, espera=5) as esperado:
        assert 0.2 < esperado < 3


def test_sin_redis_el_semaforo_no_limita(sin_redis):
    with semaforo.puesto("prueba", 1, plazo=30, espera=1), semaforo.puesto("prueba", 1, plazo=30, espera=1):
        pass


# --- Modelo: turno y métricas de cada petición


def _cliente(*respuestas):
    pendientes = list(respuestas)

    def responder(peticion):
        codigo = pendientes.pop(0)
        if codigo == 200:
            contenido = '{"entidades": []}'
            return httpx.Response(200, json={"choices": [{"message": {"content": contenido}}], "usage": {}})
        return httpx.Response(codigo, text="error")

    return httpx.Client(base_url="http://litellm/", transport=httpx.MockTransport(responder))


def _pedir(m: Modelo):
    return m.pedir([], "entidades", {}, lambda c: c, Uso())


def test_el_modelo_anota_cada_resultado_y_pide_turno_en_cada_intento():
    anotados, turnos = [], []

    class Turno:
        def __enter__(self):
            turnos.append(1)

        def __exit__(self, *a):
            return False

    m = Modelo(_cliente(429, 503, 200), "m", espera=0, turno=Turno, anotar=lambda r, s: anotados.append(r))
    _pedir(m)
    assert anotados == ["limitada", "error_servidor", "correcta"] and len(turnos) == 3


def test_el_modelo_anota_lo_que_rechaza_el_servidor():
    anotados = []
    m = Modelo(_cliente(401), "m", formato="texto", anotar=lambda r, s: anotados.append(r))
    with pytest.raises(ErrorLLM):
        _pedir(m)
    assert anotados == ["rechazada"]


def test_el_modelo_de_los_trabajos_limita_y_publica_metricas(monkeypatch):
    p = {"intentos": 1, "espera": 10, "simultaneas": 1}
    with _cliente(200) as c:
        _pedir(modelo.modelo(c, "deteccion", "m", p, None))
    datos = contadores.leer("modelo")
    assert datos["deteccion:correcta:n"] == 1 and datos["turno:n"] == 1


def test_sin_turno_el_documento_se_reintentara_mas_tarde(monkeypatch):
    monkeypatch.setattr(modelo, "ESPERA_TURNO", 0.2)
    p = {"intentos": 1, "espera": 10, "simultaneas": 1}
    with (
        semaforo.puesto(modelo.SEMAFORO, 1, plazo=30, espera=1),
        _cliente(200) as c,
        pytest.raises(ErrorLLM) as e,
    ):
        _pedir(modelo.modelo(c, "deteccion", "m", p, None))
    assert e.value.conexion  # el documento se reintenta: ver `modelo.traducir`
