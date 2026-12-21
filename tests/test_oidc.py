"""Acceso con OpenID Connect, con un proveedor simulado."""

import base64
import hashlib
import json
import os
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from django.core.cache import cache
from joserfc import jwt
from joserfc.jwk import OctKey, RSAKey

from auditoria.models import Operacion, Registro
from usuarios import oidc
from usuarios.models import Usuario
from usuarios.roles import Permiso

EMISOR = "https://identidad.ejemplo.es/realms/org"
CLAVE = RSAKey.generate_key(2048, parameters={"kid": "uno"})


class Proveedor:
    """Responde como un proveedor OpenID Connect y guarda lo que recibe."""

    def __init__(self):
        self.reclamaciones, self.clave, self.cabecera = {}, CLAVE, {"alg": "RS256", "kid": "uno"}
        self.userinfo, self.caido, self.recibido = None, False, {}

    def token(self, nonce):
        r = {
            "iss": EMISOR,
            "aud": "anonimizador",
            "sub": "id-ana",
            "exp": int(time.time()) + 300,
            "iat": int(time.time()),
            "nonce": nonce,
            "preferred_username": "Ana",
            "given_name": "Ana",
            "family_name": "Ruiz",
            "groups": ["usuarios-anonimizador"],
        } | self.reclamaciones
        return jwt.encode(self.cabecera, {k: v for k, v in r.items() if v is not None}, self.clave)

    def __call__(self, peticion: httpx.Request) -> httpx.Response:
        if self.caido:
            raise httpx.ConnectError("sin conexión", request=peticion)
        ruta = peticion.url.path
        if ruta.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": EMISOR,
                    "authorization_endpoint": f"{EMISOR}/auth",
                    "token_endpoint": f"{EMISOR}/token",
                    "jwks_uri": f"{EMISOR}/certs",
                    "userinfo_endpoint": f"{EMISOR}/userinfo",
                },
            )
        if ruta.endswith("/certs"):
            return httpx.Response(200, json={"keys": [CLAVE.as_dict(private=False)]})
        if ruta.endswith("/token"):
            datos = parse_qs(peticion.content.decode())
            self.recibido = {k: v[0] for k, v in datos.items()} | {
                "auth": peticion.headers.get("authorization")
            }
            return httpx.Response(200, json={"id_token": self.token(self.nonce), "access_token": "acceso"})
        if ruta.endswith("/userinfo"):
            return httpx.Response(200, json=self.userinfo or {})
        return httpx.Response(404)


@pytest.fixture
def proveedor(settings, monkeypatch):
    settings.OIDC_EMISOR = EMISOR
    settings.OIDC_CLIENTE, settings.OIDC_SECRETO = "anonimizador", "secreto"
    settings.OIDC_AMBITOS = ["openid", "profile", "email"]
    settings.OIDC_RECLAMACION_USUARIO, settings.OIDC_RECLAMACION_GRUPOS = "preferred_username", "groups"
    settings.OIDC_GRUPOS_POR_ROL = {
        "usuario": {"usuarios-anonimizador"},
        "administrador": {"cn=admin,ou=grupos,dc=ejemplo,dc=es"},
        "auditor": set(),
        "correspondencias": set(),
    }
    settings.AUTHENTICATION_BACKENDS = [*settings.AUTHENTICATION_BACKENDS, "usuarios.oidc.AccesoOIDC"]
    p = Proveedor()
    monkeypatch.setattr(oidc, "_cliente", lambda: httpx.Client(transport=httpx.MockTransport(p)))
    cache.clear()
    yield p
    cache.clear()


def entrar(client, proveedor, siguiente="", estado=None, **vuelta):
    r = client.get("/acceso/oidc/" + (f"?next={siguiente}" if siguiente else ""))
    assert r.status_code == 302, r.content
    destino = urlparse(r["Location"])
    parametros = {k: v[0] for k, v in parse_qs(destino.query).items()}
    proveedor.nonce = parametros.get("nonce", "")
    proveedor.parametros = parametros
    consulta = {"state": estado or parametros.get("state", ""), "code": "codigo"} | vuelta
    return client.get("/acceso/oidc/vuelta/", consulta)


def ultimo():
    return Registro.objects.filter(operacion=Operacion.ENTRAR).latest("fecha")


@pytest.mark.django_db
def test_entra_con_el_proveedor(client, proveedor):
    r = entrar(client, proveedor)
    assert r.status_code == 302 and r["Location"] == "/"
    p = proveedor.parametros
    assert (p["response_type"], p["client_id"], p["code_challenge_method"]) == (
        "code",
        "anonimizador",
        "S256",
    )
    assert p["redirect_uri"] == "http://testserver/acceso/oidc/vuelta/"
    # PKCE: el verificador que llega al proveedor corresponde al reto de la redirección.
    reto = base64.urlsafe_b64encode(hashlib.sha256(proveedor.recibido["code_verifier"].encode()).digest())
    assert reto.rstrip(b"=").decode() == p["code_challenge"]
    assert proveedor.recibido["auth"] == "Basic " + base64.b64encode(b"anonimizador:secreto").decode()
    usuario = Usuario.objects.get(username="ana")
    assert (usuario.oidc_emisor, usuario.oidc_sujeto, usuario.last_name) == (EMISOR, "id-ana", "Ruiz")
    assert not usuario.has_usable_password()
    assert usuario.has_perm(Permiso.CREAR_TRABAJOS) and not usuario.has_perm(Permiso.ADMINISTRAR)
    assert (ultimo().usuario, ultimo().resultado, ultimo().detalle) == ("ana", "correcto", {"canal": "oidc"})
    assert client.get("/").status_code == 200


@pytest.mark.django_db
def test_enlaza_la_cuenta_del_directorio_y_sigue_aunque_cambie_el_nombre(client, proveedor):
    existente = Usuario.objects.create(username="ana")
    existente.set_unusable_password()
    existente.save()
    entrar(client, proveedor)
    client.post("/salir/")
    proveedor.reclamaciones = {
        "preferred_username": "ana.ruiz",
        "groups": ["CN=Admin,OU=Grupos,DC=ejemplo,DC=es"],
    }
    entrar(client, proveedor)
    existente.refresh_from_db()
    assert (existente.username, existente.oidc_sujeto) == ("ana.ruiz", "id-ana")
    assert existente.has_perm(Permiso.ADMINISTRAR) and not existente.has_perm(Permiso.CREAR_TRABAJOS)
    assert Usuario.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("caso", ["emergencia", "otra_persona", "sin_grupo"])
def test_sin_permiso(client, proveedor, caso):
    if caso == "emergencia":
        Usuario.objects.create_user("ana", password="una-clave-local-muy-larga")
    elif caso == "otra_persona":
        Usuario.objects.create(username="ana", oidc_emisor=EMISOR, oidc_sujeto="id-otra")
    else:
        proveedor.reclamaciones = {"groups": ["otros"]}
    r = entrar(client, proveedor)
    assert r["Location"] == "/acceso/"
    assert "_auth_user_id" not in client.session
    assert (ultimo().resultado, ultimo().detalle) == ("rechazado", {"motivo": "sin_permiso", "canal": "oidc"})
    assert ultimo().usuario == "ana"
    assert "no tiene permiso" in client.get("/acceso/").content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("cambio", "motivo"),
    [
        ({"reclamaciones": {"nonce": "otro"}}, "token_no_valido"),
        ({"reclamaciones": {"aud": "otra-aplicacion"}}, "token_no_valido"),
        ({"reclamaciones": {"iss": "https://otro.ejemplo.es"}}, "token_no_valido"),
        ({"reclamaciones": {"exp": int(time.time()) - 3600}}, "token_no_valido"),
        ({"clave": RSAKey.generate_key(2048, parameters={"kid": "uno"})}, "token_no_valido"),
        # Firmado con HMAC usando la clave pública como secreto.
        (
            {
                "clave": OctKey.import_key(json.dumps(CLAVE.as_dict(private=False)).encode()),
                "cabecera": {"alg": "HS256", "kid": "uno"},
            },
            "token_no_valido",
        ),
        ({"estado": "manipulado"}, "estado_no_valido"),
        ({"vuelta": {"error": "access_denied"}}, "rechazado"),
    ],
)
def test_rechaza(client, proveedor, cambio, motivo):
    for clave in ("reclamaciones", "clave", "cabecera"):
        if clave in cambio:
            setattr(proveedor, clave, cambio[clave])
    r = entrar(client, proveedor, estado=cambio.get("estado"), **cambio.get("vuelta", {}))
    assert r["Location"] == "/acceso/"
    assert "_auth_user_id" not in client.session
    assert (ultimo().resultado, ultimo().detalle["motivo"]) == ("rechazado", motivo)
    assert not Usuario.objects.exists()


@pytest.mark.django_db
def test_el_proveedor_no_responde(client, proveedor, caplog):
    proveedor.caido = True
    r = client.get("/acceso/oidc/")
    assert r["Location"] == "/acceso/"
    assert (ultimo().resultado, ultimo().detalle["motivo"]) == ("error", "no_disponible")
    assert "el proveedor OpenID Connect no está disponible" in caplog.text


@pytest.mark.django_db
def test_grupos_desde_userinfo(client, proveedor):
    proveedor.reclamaciones = {"groups": None}
    proveedor.userinfo = {"sub": "id-ana", "groups": ["usuarios-anonimizador"]}
    entrar(client, proveedor)
    assert Usuario.objects.get(username="ana").has_perm(Permiso.CREAR_TRABAJOS)


@pytest.mark.django_db
@pytest.mark.parametrize(("siguiente", "destino"), [("/ayuda/", "/ayuda/"), ("https://otro.example/", "/")])
def test_vuelve_a_la_pagina_pedida_si_es_de_la_aplicacion(client, proveedor, siguiente, destino):
    assert entrar(client, proveedor, siguiente=siguiente)["Location"] == destino


@pytest.mark.django_db
def test_pagina_de_acceso(client, proveedor, settings):
    # Con el directorio (o la cuenta de emergencia) y el proveedor: los dos.
    settings.AUTHENTICATION_BACKENDS = ["usuarios.ldap.AccesoLDAP", "usuarios.oidc.AccesoOIDC"]
    texto = client.get("/acceso/?next=/ayuda/").content.decode()
    assert 'href="/acceso/oidc/?next=/ayuda/"' in texto and 'name="password"' in texto
    # Solo el proveedor: sin formulario.
    settings.AUTHENTICATION_BACKENDS = ["usuarios.oidc.AccesoOIDC"]
    texto = client.get("/acceso/").content.decode()
    assert "/acceso/oidc/" in texto and 'name="password"' not in texto


@pytest.mark.parametrize(
    ("cambios", "mensaje"),
    [
        (
            {"OIDC_EMISOR": "http://identidad.ejemplo.es", "DEPURACION": ""},
            "OIDC_EMISOR debe empezar por https://",
        ),
        ({"OIDC_EMISOR": EMISOR, "OIDC_CLIENTE": ""}, "OIDC_EMISOR necesita OIDC_CLIENTE y OIDC_SECRETO"),
        (
            {"OIDC_EMISOR": EMISOR, "OIDC_CLIENTE": "a", "OIDC_SECRETO": "b", "OIDC_GRUPOS_USUARIO": ""},
            "OIDC_GRUPOS_USUARIO",
        ),
    ],
)
def test_no_arranca_con_una_configuracion_incorrecta(cambios, mensaje):
    r = subprocess.run(
        [sys.executable, "-c", "import configuracion.ajustes"],
        env=os.environ | cambios,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode and mensaje in r.stderr


@pytest.mark.django_db
def test_comprobar_el_proveedor(proveedor, settings):
    from parametros.comprobaciones import comprobar
    from parametros.entorno import servicios

    settings.AUTH_LDAP_SERVER_URI = ""
    assert comprobar("directorio") == (
        True,
        "El proveedor OpenID Connect responde. El cliente y los grupos se comprueban al entrar con él.",
    )
    proveedor.caido = True
    correcto, texto = comprobar("directorio")
    assert not correcto and "no responde bien" in texto
    (oidc_,) = [s for s in servicios() if "OpenID" in str(s.nombre)]
    assert (oidc_.configurado, str(oidc_.estado), oidc_.seccion) == (True, "Conexión cifrada", "seguridad")
