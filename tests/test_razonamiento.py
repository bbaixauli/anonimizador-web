"""Parámetros adicionales del modelo, detección del razonamiento y lista de modelos del servidor."""

import json
from typing import ClassVar

import httpx
import pytest
from ayuda_ldap import entrar

from motor.llm import Modelo, Uso, parametros
from parametros import comprobaciones
from parametros.secciones import Modelo as SeccionModelo
from parametros.valores import guardar, leer

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]

LISTA = {"data": [{"id": "rapido"}, {"id": "pensador"}, {"id": "ojos"}]}
INFO = {
    "data": [
        {"model_name": "pensador", "model_info": {"supports_reasoning": True}},
        {"model_name": "ojos", "model_info": {"supports_vision": True}},
    ]
}


def respuesta(contenido="OK", salida=2, razonamiento=None, **mensaje):
    uso = {"prompt_tokens": 10, "completion_tokens": salida}
    if razonamiento is not None:
        uso["completion_tokens_details"] = {"reasoning_tokens": razonamiento}
    return httpx.Response(
        200, json={"choices": [{"message": {"content": contenido, **mensaje}}], "usage": uso}
    )


@pytest.fixture
def servidor(settings, monkeypatch):
    """LiteLLM simulado. `servidor.chat` decide la respuesta según el cuerpo de la petición."""

    class Servidor:
        cuerpos: ClassVar[list[dict]] = []
        chat = staticmethod(lambda cuerpo: respuesta())
        lista = LISTA
        info = INFO

    def responder(peticion):
        ruta = peticion.url.path
        if ruta.endswith("/chat/completions"):
            cuerpo = json.loads(peticion.content)
            Servidor.cuerpos.append(cuerpo)
            return Servidor.chat(cuerpo)
        if ruta.endswith("/model/info"):
            return httpx.Response(200, json=Servidor.info)
        if isinstance(Servidor.lista, Exception):
            raise Servidor.lista
        return httpx.Response(200, json=Servidor.lista)

    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    settings.LITELLM_CABECERAS = {"Authorization": "Bearer clave"}
    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(responder), **kw)
    )
    Servidor.cuerpos = []
    return Servidor


def comprobar(client):
    entrar(client, "admin")
    return client.post("/administracion/conexion/modelo/", follow=True).content.decode()


# Parámetros adicionales


@pytest.mark.parametrize(
    ("valor", "error"),
    [
        ("[1, 2]", "Debe ser un objeto JSON"),
        ('{"model": "otro"}', "No se puede cambiar model"),
        ('{"messages": [], "stream": true}', "No se puede cambiar messages, stream"),
        ("{no es json", "JSON"),
        (json.dumps({"x": "a" * 2100}), "demasiado largo"),
    ],
)
def test_los_parametros_adicionales_no_validos_se_explican(valor, error):
    f = SeccionModelo(vars(leer("modelo")) | {"adicionales": valor})
    assert not f.is_valid()
    assert error in str(f.errors["adicionales"])


def test_los_parametros_adicionales_se_guardan_y_se_envian(client, servidor):
    entrar(client, "admin")
    datos = {k: v for k, v in vars(leer("modelo")).items() if k not in ("adicionales", "adicionales_vision")}
    datos |= {"deteccion": "rapido", "adicionales": '{"reasoning_effort": "minimal", "temperature": 1}'}
    r = client.post("/administracion/configuracion/modelo/", datos)
    assert r.status_code == 302
    assert leer("modelo").adicionales == {"reasoning_effort": "minimal", "temperature": 1}
    assert leer("modelo").adicionales_vision == {}


def test_los_adicionales_se_suman_a_los_de_cada_peticion():
    assert parametros(None) == {"temperature": 0}
    assert parametros({"think": False}) == {"temperature": 0, "think": False}
    assert parametros({"temperature": 1}) == {"temperature": 1}  # algunos modelos solo admiten 1


def test_el_proceso_envia_los_adicionales_y_cuenta_el_razonamiento(monkeypatch):
    from trabajos import modelo as acceso

    cuerpos = []

    def responder(peticion):
        cuerpos.append(json.loads(peticion.content))
        return respuesta('{"entidades": []}', salida=30, razonamiento=25)

    original = httpx.Client
    monkeypatch.setattr(
        acceso.red, "cliente", lambda *a, **kw: original(transport=httpx.MockTransport(responder), **kw)
    )
    monkeypatch.setattr(acceso.settings, "LITELLM_BASE_URL", "http://litellm.test/v1")
    configuracion = {
        "modelo": vars(leer("modelo")) | {"deteccion": "pensador", "adicionales": {"think": False}}
    }
    _, uso = acceso.detectar("Texto sin datos.", configuracion, {"PERSONA": "nombres"}, lambda _p: None)
    assert cuerpos[0]["think"] is False and cuerpos[0]["temperature"] == 0
    assert uso.tokens_razonamiento == 25


def test_el_uso_suma_los_tokens_de_razonamiento():
    def responder(peticion):
        return respuesta('{"entidades": []}', salida=40, razonamiento=30)

    with httpx.Client(transport=httpx.MockTransport(responder), base_url="http://x/") as c:
        uso = Uso()
        Modelo(c, "m", intentos=1).pedir([], "n", {}, lambda contenido: contenido, uso)
    assert (uso.tokens_salida, uso.tokens_razonamiento) == (40, 30)


# Comprobación de la conexión


def test_sin_razonamiento_la_comprobacion_es_correcta(client, servidor):
    guardar("modelo", {"deteccion": "rapido", "adicionales": {"reasoning_effort": "minimal"}})
    html = comprobar(client)
    assert "aviso-success" in html
    assert "Acepta los parámetros adicionales." in html
    assert servidor.cuerpos[0]["reasoning_effort"] == "minimal"


def test_propone_la_primera_forma_que_quita_el_razonamiento(client, servidor):
    def chat(cuerpo):
        if cuerpo.get("chat_template_kwargs") == {"enable_thinking": False}:
            return respuesta(salida=2, razonamiento=0)
        if cuerpo.get("reasoning_effort") == "none":
            return httpx.Response(400, json={"error": "valor no admitido"})
        return respuesta(salida=300, razonamiento=290)  # ignora el resto

    servidor.chat = staticmethod(chat)
    guardar("modelo", {"deteccion": "pensador"})
    html = comprobar(client)
    assert "aviso-warning" in html
    assert "ha usado 290 tokens de razonamiento" in html
    assert "Con {&quot;chat_template_kwargs&quot;: {&quot;enable_thinking&quot;: false}}" in html
    assert "deja de razonar" in html


def test_si_ninguna_forma_lo_quita_recomienda_otro_modelo(client, servidor):
    servidor.chat = staticmethod(lambda cuerpo: respuesta("<think>Pienso</think>OK", salida=8))
    guardar("modelo", {"deteccion": "pensador"})
    html = comprobar(client)
    assert "devuelve su razonamiento junto a la respuesta" in html
    assert "Elige un modelo sin razonamiento" in html
    assert len(servidor.cuerpos) == 1 + len(comprobaciones.SIN_RAZONAMIENTO)


def test_propone_la_que_mas_lo_reduce(client, servidor):
    def chat(cuerpo):
        return (
            respuesta(salida=40, razonamiento=30)
            if cuerpo.get("reasoning_effort") == "minimal"
            else (respuesta(salida=400))
        )

    servidor.chat = staticmethod(chat)
    guardar("modelo", {"deteccion": "pensador"})
    html = comprobar(client)
    assert "ha usado 400 tokens para responder «OK»" in html
    assert "razona menos (30 tokens)" in html


def test_detecta_si_rechaza_los_parametros_adicionales(client, servidor):
    def chat(cuerpo):
        return httpx.Response(400, json={"error": "x"}) if "think" in cuerpo else respuesta()

    servidor.chat = staticmethod(chat)
    guardar("modelo", {"deteccion": "rapido", "adicionales": {"think": False}})
    html = comprobar(client)
    assert "aviso-error" in html
    assert "rechaza los parámetros adicionales (error 400): sin ellos responde bien" in html


# Lista de modelos del servidor


def test_los_modelos_se_eligen_de_la_lista_del_servidor(client, servidor):
    guardar("modelo", {"deteccion": "retirado"})
    entrar(client, "admin")
    html = client.get("/administracion/configuracion/modelo/").content.decode()
    assert '<select name="deteccion"' in html
    assert '<option value="pensador">pensador (razona: lento)</option>' in html
    assert '<option value="ojos">ojos (lee imágenes)</option>' in html  # solo en el de visión
    assert '<option value="ojos">ojos</option>' in html
    assert '<option value="retirado" selected>retirado (LiteLLM ya no lo ofrece)</option>' in html


def test_si_el_servidor_solo_ofrece_uno_se_propone(client, servidor):
    servidor.lista = {"data": [{"id": "unico"}]}
    entrar(client, "admin")
    html = client.get("/administracion/configuracion/modelo/").content.decode()
    assert '<option value="unico" selected>unico</option>' in html


def test_sin_lista_se_escribe_el_nombre(client, servidor):
    servidor.lista = httpx.ConnectError("caido")
    entrar(client, "admin")
    html = client.get("/administracion/configuracion/modelo/").content.decode()
    assert '<input type="text" name="deteccion"' in html
    assert "No se ha podido obtener la lista de modelos de LiteLLM" in html
