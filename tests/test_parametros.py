import json

import httpx
import pytest
from ayuda_ldap import entrar
from django import forms
from django.core.exceptions import ValidationError
from django_auth_ldap.config import LDAPSearch

from auditoria.models import Registro
from parametros import comprobaciones
from parametros.comprobaciones import comprobar
from parametros.models import Parametro
from parametros.secciones import SECCIONES
from parametros.valores import guardar, leer

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]


@pytest.mark.parametrize("nombre", SECCIONES)
def test_cada_parametro_tiene_etiqueta_y_un_valor_por_defecto_valido(nombre):
    f = SECCIONES[nombre](vars(leer(nombre)))
    assert f.is_valid(), f.errors
    for campo in f.fields.values():
        assert campo.label
        if isinstance(campo, forms.IntegerField):
            for fuera in (campo.min_value - 1, campo.max_value + 1):
                with pytest.raises(ValidationError):
                    campo.clean(fuera)


def test_guardar_y_restaurar():
    assert guardar("modelo", {"espera": 60, "intentos": 3}) == ["modelo.espera"]
    assert leer("modelo").espera == 60
    assert guardar("modelo", {"espera": 60}) == []
    guardar("modelo", {"espera": 120})
    assert not Parametro.objects.exists()
    with pytest.raises(KeyError):
        guardar("modelo", {"clave_api": "x"})


def test_la_configuracion_se_cambia_y_queda_auditada(client):
    entrar(client, "admin")
    for nombre in SECCIONES:
        assert client.get(f"/administracion/configuracion/{nombre}/").status_code == 200
    ruta = "/administracion/configuracion/retencion/"
    datos = vars(leer("retencion")) | {"resultados": 48}
    r = client.post(ruta, datos, follow=True)
    assert "Los cambios se han guardado" in r.content.decode()
    assert leer("retencion").resultados == 48
    registro = Registro.objects.first()
    assert (registro.operacion, registro.usuario) == ("cambiar_configuracion", "admin")
    assert registro.detalle == {"parametros": ["retencion.resultados"]}
    r = client.post(ruta, datos | {"resultados": 0})
    assert r.context["form"].errors and leer("retencion").resultados == 48


@pytest.mark.parametrize("usuario", ["usuario", "auditor"])
def test_solo_para_administradores(client, usuario):
    entrar(client, usuario)
    assert client.get("/administracion/configuracion/").status_code == 403
    assert client.post("/administracion/conexion/modelo/").status_code == 403
    assert "Configuración" not in client.get("/").content.decode()


def test_comprobar_el_directorio(settings):
    assert comprobar("directorio") == (
        True,
        "Hay conexión cifrada y la búsqueda encuentra todos los grupos configurados.",
    )
    grupos, roles = settings.AUTH_LDAP_GROUP_SEARCH, settings.AUTH_LDAP_GRUPOS_POR_ROL
    usuarios_ = "cn=anonimizador-usuarios,ou=grupos,dc=ejemplo,dc=test"
    settings.AUTH_LDAP_GRUPOS_POR_ROL = {"usuario": {usuarios_}}
    settings.AUTH_LDAP_GROUP_SEARCH = LDAPSearch(
        "ou=personas,dc=ejemplo,dc=test", grupos.scope, grupos.filterstr
    )
    assert comprobar("directorio")[1] == (
        f"LDAP_GRUPOS_USUARIO: el grupo «{usuarios_}» está fuera de LDAP_BASE_GRUPOS «ou=personas,dc=ejemplo,dc=test»."
    )
    settings.AUTH_LDAP_GROUP_SEARCH = LDAPSearch(grupos.base_dn, grupos.scope, "(objectClass=person)")
    assert comprobar("directorio")[1] == (
        f"LDAP_GRUPOS_USUARIO: el grupo «{usuarios_}» no cumple LDAP_FILTRO_GRUPOS «(objectClass=person)»."
    )
    settings.AUTH_LDAP_GROUP_SEARCH = grupos
    settings.AUTH_LDAP_GRUPOS_POR_ROL = {"usuario": {"cn=otro,dc=ejemplo,dc=test"}}
    assert (
        comprobar("directorio")[1] == "LDAP_GRUPOS_USUARIO: no existe el grupo «cn=otro,dc=ejemplo,dc=test»."
    )
    settings.AUTH_LDAP_GRUPOS_POR_ROL = roles
    usuarios = settings.AUTH_LDAP_USER_SEARCH
    settings.AUTH_LDAP_USER_SEARCH = LDAPSearch(
        "ou=nadie,dc=ejemplo,dc=test", usuarios.scope, usuarios.filterstr
    )
    esperado = (
        "LDAP_BASE_USUARIOS «ou=nadie,dc=ejemplo,dc=test» no existe: el directorio solo encuentra hasta "
    )
    assert comprobar("directorio") == (False, esperado + "«dc=ejemplo,dc=test».")
    settings.AUTH_LDAP_USER_SEARCH = usuarios
    settings.AUTH_LDAP_BIND_PASSWORD = "clave-secreta"
    assert comprobar("directorio") == (False, "El directorio rechaza la cuenta de consulta.")


LISTA = httpx.Response(200, json={"data": [{"id": "uno"}]})
RESPUESTA = httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})


@pytest.mark.parametrize(
    ("lista", "prueba", "modelo", "esperado"),
    [
        (LISTA, RESPUESTA, "uno", "el de detección ha respondido a una petición de prueba en"),
        (LISTA, RESPUESTA, "otro", "no ofrece estos modelos: otro"),
        (httpx.Response(200, json={"data": []}), RESPUESTA, "", "falta elegir"),
        (httpx.Response(401, text="clave-secreta"), RESPUESTA, "uno", "error 401"),
        (httpx.Response(200, text="<html>"), RESPUESTA, "uno", "No hay conexión"),
        (httpx.ConnectError("clave-secreta"), RESPUESTA, "uno", "No hay conexión con LiteLLM (ConnectError)"),
        (LISTA, httpx.ReadTimeout("clave-secreta"), "uno", "no responde a una petición de prueba en 120 s"),
        (LISTA, httpx.Response(500, text="clave-secreta"), "uno", "petición de prueba con el error 500"),
        (LISTA, httpx.Response(200, text="<html>"), "uno", "falla una petición de prueba"),
    ],
)
def test_comprobar_el_modelo(client, settings, monkeypatch, lista, prueba, modelo, esperado):
    def responder(peticion):
        assert peticion.headers["authorization"] == "Bearer clave-secreta"
        if peticion.url.path.endswith("/chat/completions"):
            assert json.loads(peticion.content)["model"] == modelo
            respuesta = prueba
        else:
            respuesta = lista
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta

    settings.LITELLM_BASE_URL = "http://litellm.test/v1"
    settings.LITELLM_CABECERAS = {"Authorization": "Bearer clave-secreta"}
    original = httpx.Client
    monkeypatch.setattr(
        comprobaciones.httpx,
        "Client",
        lambda **kw: original(transport=httpx.MockTransport(responder), **kw),
    )
    guardar("modelo", {"deteccion": modelo})
    entrar(client, "admin")
    html = client.post("/administracion/conexion/modelo/", follow=True).content.decode()
    assert esperado in html
    assert "clave-secreta" not in html
    assert Registro.objects.first().detalle == {"motivo": "modelo"}


def test_servicios_sin_configurar(client, settings):
    settings.LITELLM_BASE_URL = settings.EMAIL_HOST = ""
    assert comprobar("modelo") == (False, "No está configurado: falta LITELLM_BASE_URL.")
    assert comprobar("correo") == (False, "No está configurado: falta SMTP_SERVIDOR.")


def test_comprobar_el_correo(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_HOST, settings.EMAIL_PORT = "127.0.0.1", 1
    assert comprobar("correo")[1] == "No hay conexión con el servidor de correo (ConnectionRefusedError)."
