import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest

from motor.extraccion import RECONOCIDO, Extraido, extraer
from motor.llm import ErrorLLM
from motor.vision import Leida, combinar, interpretar
from parametros import comprobaciones
from parametros.comprobaciones import PRUEBA_VISION, comprobar
from parametros.valores import guardar, leer
from trabajos import lectura, modelo
from trabajos.errores import AVISOS, ErrorProceso

sys.path.insert(0, str(Path(__file__).parent))
from test_reconocimiento import escaneado

con_tesseract = pytest.mark.skipif(not shutil.which("tesseract"), reason="sin Tesseract")
LINEAS = ["Resolución del expediente", "Comparece Ana Ruiz Gómez", "con DNI 12345678Z", "en Ávila."]
# Lo que hay en la imagen difiere de lo que «lee» el modelo simulado: así se distingue cada lectura.
EN_IMAGEN = [linea.replace("12345678Z", "12345678H") for linea in LINEAS]


# --- Respuesta del modelo


@pytest.mark.parametrize(
    "contenido",
    [
        '{"lineas": ["Uno", "", "Dos"]}',
        '```json\n{"lineas": ["Uno", "Dos"]}\n```',
        '<think>a ver</think>{"lineas": ["Uno", "Dos"]}',
        '{"lineas": [{"texto": "Uno", "caja": [0, 0, 1, 1]}, {"texto": "Dos"}]}',
    ],
)
def test_interpretar(contenido):
    assert interpretar(contenido) == ["Uno", "Dos"]


@pytest.mark.parametrize("contenido", ["", "no", '{"otra": []}', '{"lineas": [3]}', '{"lineas": "x"}'])
def test_interpretar_rechaza(contenido):
    with pytest.raises(ErrorLLM):
        interpretar(contenido)


# --- Combinación


def palabras(*lineas):
    """Palabras de Tesseract: cada línea a 40 píxeles de la anterior, y cada palabra de 100 de ancho."""
    return [
        Leida(p, (i * 110, n * 40, i * 110 + 100, n * 40 + 30))
        for n, linea in enumerate(lineas)
        for i, p in enumerate(linea.split())
    ]


def test_el_texto_del_modelo_toma_la_caja_de_tesseract():
    c = combinar(
        palabras("Comparece Ana Ruiz", "con DNI 123456787"), ["Comparece Ana Ruiz", "con DNI 12345678Z"]
    )
    assert ("12345678Z", (220, 40, 320, 70)) in c.palabras
    assert c.aproximadas == 0 and c.sin_situar == []


def test_lo_que_tesseract_no_leyo_ocupa_el_hueco():
    c = combinar(palabras("Comparece Ana xxxxxx Gómez"), ["Comparece Ana Ruiz Gómez"])
    assert ("Ruiz", (210, 0, 330, 30)) in c.palabras  # el hueco entre sus vecinas, que tapa lo leído mal
    c = combinar(palabras("Comparece Ana Gómez"), ["Comparece Ana Ruiz Gómez"])
    assert c.aproximadas == 1
    [(_t, caja)] = [x for x in c.palabras if x[0] == "Ruiz"]
    assert caja[1:] == (0, 320, 30) or caja == (0, 0, 320, 30)  # el hueco entre vecinas, o la línea entera


def test_una_linea_que_no_esta_en_la_pagina_no_se_situa():
    c = combinar(
        palabras("Comparece Ana Ruiz"), ["Comparece Ana Ruiz", "Texto que el modelo se ha inventado"]
    )
    assert c.sin_situar == ["Texto que el modelo se ha inventado"]


# --- Lectura de un documento


def litellm(monkeypatch, responder):
    """Sustituye el cliente de LiteLLM; `responder` recibe el cuerpo de la petición."""
    llamadas = []

    def transporte(peticion):
        cuerpo = json.loads(peticion.content)
        llamadas.append(cuerpo)
        return responder(cuerpo)

    def cliente(espera):
        return httpx.Client(base_url="http://litellm.test/v1/", transport=httpx.MockTransport(transporte))

    monkeypatch.setattr(modelo, "cliente", cliente)
    return llamadas


def respuesta(lineas, tokens=(1000, 50)):
    contenido = json.dumps({"lineas": lineas})
    uso = {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]}
    return httpx.Response(200, json={"choices": [{"message": {"content": contenido}}], "usage": uso})


def configuracion(vision="siempre", nombre="vision-1", confianza=70):
    return {
        "lectura": vars(leer("lectura")) | {"vision": vision, "confianza": confianza},
        "proceso": vars(leer("proceso")),
        "modelo": vars(leer("modelo")) | {"vision": nombre, "intentos": 1},
    }


def leer_doc(monkeypatch, settings, config, responder=lambda c: respuesta(LINEAS)):
    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    llamadas = litellm(monkeypatch, responder)
    datos, _ = escaneado(texto=EN_IMAGEN)
    e = Extraido(extraer(datos))
    avisos, uso = lectura.leer_escaneadas(datos, e, config)
    return e, avisos, uso, llamadas


pytestmark = pytest.mark.django_db


@con_tesseract
def test_sin_vision_solo_tesseract(monkeypatch, settings):
    e, avisos, uso, llamadas = leer_doc(monkeypatch, settings, configuracion("desactivado"))
    assert llamadas == [] and avisos == [] and uso.llamadas == 0
    assert "Ana Ruiz Gómez" in e.texto and "12345678Z" not in e.texto


@con_tesseract
def test_la_vision_complementa_a_tesseract(monkeypatch, settings):
    e, avisos, uso, llamadas = leer_doc(monkeypatch, settings, configuracion())
    assert avisos == []
    assert e.texto.count("Ana Ruiz Gómez") == 2  # las dos lecturas
    assert "12345678H" in e.texto  # lo de Tesseract se conserva
    i = e.texto.index("12345678Z")
    [z] = e.zonas(i, i + 9)
    j = e.texto.index("12345678H")
    assert z == e.zonas(j, j + 9)[0] and z.origen == RECONOCIDO  # con la posición de Tesseract
    assert (uso.llamadas, uso.tokens_entrada, uso.tokens_salida) == (1, 1000, 50)
    imagen = llamadas[0]["messages"][0]["content"][1]["image_url"]["url"]
    assert imagen.startswith("data:image/png;base64,") and llamadas[0]["model"] == "vision-1"


@con_tesseract
def test_solo_en_las_paginas_dudosas(monkeypatch, settings):
    _e, avisos, _uso, llamadas = leer_doc(monkeypatch, settings, configuracion("dudosas"))
    assert llamadas == [] and avisos == []  # se lee con mucha confianza
    _e, avisos, _uso, llamadas = leer_doc(monkeypatch, settings, configuracion("dudosas", confianza=99))
    assert len(llamadas) == 1 and avisos == []


@con_tesseract
def test_sin_vision_una_pagina_dudosa_genera_un_aviso(monkeypatch, settings):
    _e, avisos, _uso, _ll = leer_doc(monkeypatch, settings, configuracion("desactivado", confianza=99))
    assert avisos == ["ocr_baja_confianza"]


@con_tesseract
def test_si_el_modelo_falla_se_usa_tesseract_y_se_avisa(monkeypatch, settings):
    e, avisos, _uso, _ll = leer_doc(monkeypatch, settings, configuracion(), lambda c: httpx.Response(400))
    assert avisos == ["vision_fallo"]
    assert "Ana Ruiz Gómez" in e.texto


@con_tesseract
def test_sin_modelo_configurado_se_avisa(monkeypatch, settings):
    e, avisos, _uso, llamadas = leer_doc(monkeypatch, settings, configuracion(nombre=""))
    assert avisos == ["vision_no_disponible"] and llamadas == []
    assert "Ana Ruiz" in e.texto


@con_tesseract
def test_lo_que_no_se_puede_situar_ocupa_toda_la_zona(monkeypatch, settings):
    lineas = [*LINEAS, "Firma: Luis Gil"]
    e, avisos, _uso, _ll = leer_doc(monkeypatch, settings, configuracion(), lambda c: respuesta(lineas))
    assert avisos == ["vision_sin_situar"]
    i = e.texto.index("Luis Gil")
    [z] = e.zonas(i, i + 8)
    assert z.caja == pytest.approx(tuple(e.paginas[0]["ocr"][0]), abs=0.5)
    assert set(AVISOS) >= {"vision_fallo", "vision_no_disponible", "vision_sin_situar", "ocr_baja_confianza"}


def test_sin_tesseract_el_documento_falla(monkeypatch):
    monkeypatch.setattr(lectura.Tesseract, "__init__", lambda self: (_ for _ in ()).throw(lectura.SinOCR()))
    datos, _ = escaneado()
    with pytest.raises(ErrorProceso) as e:
        lectura.leer_escaneadas(datos, Extraido(extraer(datos)), configuracion())
    assert e.value.codigo == "ocr_no_disponible"


# --- Prueba desde la configuración


@pytest.mark.parametrize(
    ("info", "contenido", "esperado"),
    [
        ([{"model_name": "vision-1", "model_info": {"supports_vision": True}}], PRUEBA_VISION, True),
        ([], PRUEBA_VISION.upper(), True),
        ([{"model_name": "vision-1", "model_info": {"supports_vision": False}}], PRUEBA_VISION, False),
        ([], "No veo ninguna imagen", False),
    ],
)
def test_probar_el_modelo_con_vision(settings, monkeypatch, info, contenido, esperado):
    def responder(peticion):
        if peticion.url.path.endswith("/model/info"):
            return httpx.Response(200, json={"data": info})
        cuerpo = json.loads(peticion.content)
        assert cuerpo["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png")
        return respuesta([contenido])

    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    original = httpx.Client
    monkeypatch.setattr(
        comprobaciones.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(responder), **kw)
    )
    guardar("modelo", {"deteccion": "det", "vision": "vision-1"})
    bien, mensaje = comprobar("vision")
    assert bien is esperado, mensaje


def test_probar_sin_modelo_con_vision(settings):
    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    bien, mensaje = comprobar("vision")
    assert not bien and "Falta elegir el modelo con visión" in mensaje
