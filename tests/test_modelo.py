"""Conexión de los trabajos con el modelo."""

import json
import logging

import httpx
import pytest

from trabajos import modelo
from trabajos.errores import ErrorProceso

CONFIG = {
    "modelo": {"deteccion": "m", "espera": 5, "intentos": 1, "fragmento": 500, "concurrencia": 2},
}
TEXTO = "Firma Ana Ruiz. "


@pytest.fixture
def servidor(settings, monkeypatch):
    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    settings.LITELLM_CABECERAS = {"Authorization": "Bearer clave"}
    original = httpx.Client

    def poner(manejador):
        monkeypatch.setattr(
            modelo.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(manejador), **kw)
        )

    return poner


def respuesta(entidades, **extra):
    contenido = json.dumps({"entidades": entidades})
    return httpx.Response(200, json={"choices": [{"message": {"content": contenido}} | extra]})


def detectar(texto=TEXTO, config=CONFIG):
    return modelo.detectar(texto, config, {"PERSONA": "nombre"}, lambda _: None)


def test_detecta(servidor):
    def manejador(r):
        assert str(r.url) == "http://litellm.test/v1/chat/completions"
        assert r.headers["authorization"] == "Bearer clave"
        return respuesta([{"infotipo": "PERSONA", "texto": "Ana Ruiz"}])

    servidor(manejador)
    detecciones, uso = detectar()
    assert [(d.inicio, d.fin, d.infotipo) for d in detecciones] == [(6, 14, "PERSONA")]
    assert uso.llamadas == 1


@pytest.mark.parametrize(
    ("r", "codigo", "reintentable"),
    [
        (httpx.Response(503, text=TEXTO), "modelo_no_disponible", True),
        (httpx.Response(429, text=TEXTO), "modelo_no_disponible", True),
        (httpx.Response(401, text=TEXTO), "modelo_rechaza", False),
        (httpx.Response(200, json={"choices": [{"message": {"content": TEXTO}}]}), "modelo_respuesta", False),
        (respuesta([], finish_reason="length"), "modelo_rechaza", False),
    ],
)
def test_los_fallos_no_dejan_rastro_del_texto(servidor, caplog, r, codigo, reintentable):
    caplog.set_level(logging.DEBUG)
    servidor(lambda _: r)
    with pytest.raises(ErrorProceso) as e:
        detectar()
    assert (e.value.codigo, e.value.reintentable) == (codigo, reintentable)
    assert "Ana" not in caplog.text
    assert e.value.__suppress_context__


def test_sin_configurar(servidor, settings):
    sin_modelo = {"modelo": CONFIG["modelo"] | {"deteccion": ""}}
    with pytest.raises(ErrorProceso, match="modelo_sin_configurar"):
        detectar(config=sin_modelo)
    settings.LITELLM_BASE_URL = ""
    with pytest.raises(ErrorProceso, match="modelo_sin_configurar"):
        detectar()


def test_la_deteccion_registra_peticiones_tokens_y_tiempos(servidor, caplog):
    cuerpo = {
        "choices": [{"message": {"content": json.dumps({"entidades": []})}}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 6},
    }
    servidor(lambda r: httpx.Response(200, json=cuerpo))
    caplog.set_level(logging.INFO)
    detectar()
    linea = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("detección:"))
    assert "1 peticiones, 0 reintentos, 40 tokens de entrada y 6 de salida (6 de media" in linea
    assert "Ana" not in caplog.text
