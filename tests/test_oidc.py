"""Acceso con OpenID Connect, con un proveedor simulado."""

import base64
import hashlib
import json
import os
import re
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
                    "end_session_endpoint": f"{EMISOR}/logout",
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


def aviso_de_cierre(**cambios) -> str:
    r = {
        "iss": EMISOR,
        "aud": "anonimizador",
        "sub": "id-ana",
        "iat": int(time.time()),
        "jti": "uno",
        "sid": "sesion",
        "events": {oidc.EVENTO_CIERRE: {}},
    } | cambios
    return jwt.encode({"alg": "RS256", "kid": "uno"}, {k: v for k, v in r.items() if v is not None}, CLAVE)


@pytest.mark.django_db
def test_salir_cierra_tambien_la_sesion_en_el_proveedor(client, proveedor):
    entrar(client, proveedor)
    token = client.session["oidc_token_identidad"]
    r = client.post("/salir/", REMOTE_ADDR="127.0.0.1")
    destino = urlparse(r["Location"])
    assert r.status_code == 302 and f"{destino.scheme}://{destino.netloc}{destino.path}" == f"{EMISOR}/logout"
    assert parse_qs(destino.query) == {
        "id_token_hint": [token],
        "client_id": ["anonimizador"],
        "post_logout_redirect_uri": ["http://testserver/acceso/"],
    }
    assert client.get("/").status_code == 302  # ya ha salido de la aplicación


def test_la_politica_de_contenido_permite_ir_al_proveedor_al_salir(settings):
    from nucleo.seguridad import _politica

    settings.OIDC_EMISOR = EMISOR
    assert "form-action 'self' https://identidad.ejemplo.es;" in _politica()
    settings.OIDC_EMISOR = ""
    assert "form-action 'self';" in _politica()


@pytest.mark.django_db
def test_el_proveedor_avisa_del_cierre_de_la_sesion(client, proveedor):
    entrar(client, proveedor)
    assert client.get("/").status_code == 200
    otro = type(client)()
    assert otro.post("/acceso/oidc/cierre/", {"logout_token": aviso_de_cierre()}).status_code == 200
    aviso = Registro.objects.filter(operacion=Operacion.SALIR).latest("fecha")
    assert (aviso.usuario, aviso.detalle) == ("ana", {"motivo": "aviso_del_proveedor", "canal": "oidc"})
    r = client.get("/")
    assert r.status_code == 302 and r["Location"].startswith("/acceso/")
    salida = Registro.objects.filter(operacion=Operacion.SALIR).latest("fecha")
    assert salida.detalle == {"motivo": "cierre_en_el_proveedor"}
    # Una sesión nueva no se ve afectada por el aviso anterior.
    time.sleep(0.01)
    entrar(client, proveedor)
    assert client.get("/").status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "cambios",
    [
        {"iss": "https://otro.example"},
        {"aud": "otra-aplicacion"},
        {"iat": int(time.time()) - 3600},
        {"events": None},
        {"nonce": "n"},
        {"sub": None},
    ],
)
def test_rechaza_avisos_de_cierre_no_validos(client, proveedor, cambios):
    entrar(client, proveedor)
    r = type(client)().post("/acceso/oidc/cierre/", {"logout_token": aviso_de_cierre(**cambios)})
    assert r.status_code == 400
    assert client.get("/").status_code == 200


@pytest.mark.django_db
def test_aviso_de_cierre_firmado_con_otra_clave(client, proveedor):
    otra = RSAKey.generate_key(2048, parameters={"kid": "uno"})
    token = jwt.encode({"alg": "RS256", "kid": "uno"}, {"iss": EMISOR}, otra)
    assert client.post("/acceso/oidc/cierre/", {"logout_token": token}).status_code == 400
    assert client.post("/acceso/oidc/cierre/", {}).status_code == 400


@pytest.mark.django_db
def test_los_tokens_de_la_api_exigen_entrar_de_vez_en_cuando(client, proveedor):
    from datetime import timedelta

    from django.test import Client
    from django.utils import timezone

    from parametros.valores import guardar
    from usuarios.ldap import sigue_con_acceso
    from usuarios.roles import Rol

    guardar("api", {"activa": True, "renovacion": 30})
    entrar(client, proveedor)
    assert "30 días sin entrar" in client.get("/api/tokens/").content.decode()
    datos = {
        "nombre": "Registro",
        "caduca": (timezone.localdate() + timedelta(days=60)).isoformat(),
        "direcciones": "",
        "documentos_dia": 0,
        "documentos_mes": 0,
        "modo-modo": "pseudonimizar:tokenizar",
        "datos-infotipos": ["PERSONA"],
        "datos-coherente": "on",
    }
    r = client.post("/api/tokens/nuevo/", datos)
    valor = re.search(r'value="(anon_[^"]+)"', r.content.decode())[1]
    api = Client(headers={"Authorization": f"Bearer {valor}"})
    pk = "00000000-0000-0000-0000-000000000000"
    assert api.get(f"/api/v1/lotes/{pk}/").status_code == 404  # el token funciona
    ana = Usuario.objects.get(username="ana")
    assert sigue_con_acceso(ana, Rol.USUARIO)
    Usuario.objects.filter(pk=ana.pk).update(last_login=timezone.now() - timedelta(days=31))
    cache.clear()
    r = api.get(f"/api/v1/lotes/{pk}/")
    assert r.status_code == 403 and r.json()["error"]["codigo"] == "acceso_por_renovar"
    ana.groups.clear()
    Usuario.objects.filter(pk=ana.pk).update(last_login=timezone.now())
    cache.clear()
    assert api.get(f"/api/v1/lotes/{pk}/").json()["error"]["codigo"] == "cuenta_sin_acceso"


@pytest.fixture
def segundo_factor(settings, proveedor):
    from parametros.valores import guardar

    settings.OIDC_ACR_SEGUNDO_FACTOR = "segundo-factor"
    settings.OIDC_GRUPOS_POR_ROL = settings.OIDC_GRUPOS_POR_ROL | {"auditor": {"auditores"}}

    def politica(valor):
        guardar("seguridad", {"segundo_factor": valor})

    return politica


@pytest.mark.django_db
def test_segundo_factor_para_todos_se_pide_desde_el_principio(client, proveedor, segundo_factor):
    segundo_factor("todos")
    proveedor.reclamaciones = {"acr": "segundo-factor"}
    r = entrar(client, proveedor)
    assert proveedor.parametros["acr_values"] == "segundo-factor"
    assert r["Location"] == "/"


@pytest.mark.django_db
def test_segundo_factor_solo_para_gestion(client, proveedor, segundo_factor):
    segundo_factor("gestion")
    proveedor.reclamaciones = {"acr": "contrasena"}
    # Sin rol de gestión, basta la contraseña.
    assert entrar(client, proveedor)["Location"] == "/"
    assert "acr_values" not in proveedor.parametros
    client.post("/salir/", REMOTE_ADDR="127.0.0.1")

    proveedor.reclamaciones = {"acr": "contrasena", "groups": ["usuarios-anonimizador", "auditores"]}
    r = entrar(client, proveedor)
    # Vuelve al proveedor pidiéndolo, sin haber entrado todavía.
    assert parse_qs(urlparse(r["Location"]).query)["acr_values"] == ["segundo-factor"]
    assert client.get("/").status_code == 302
    proveedor.nonce = parse_qs(urlparse(r["Location"]).query)["nonce"][0]
    estado = parse_qs(urlparse(r["Location"]).query)["state"][0]
    proveedor.reclamaciones["acr"] = "segundo-factor"
    assert client.get("/acceso/oidc/vuelta/", {"state": estado, "code": "codigo"})["Location"] == "/"
    assert client.get("/").status_code == 200


@pytest.mark.django_db
def test_sin_segundo_factor_cuando_se_ha_pedido(client, proveedor, segundo_factor):
    segundo_factor("todos")
    proveedor.reclamaciones = {"acr": "contrasena"}
    r = entrar(client, proveedor)
    assert r["Location"] == "/acceso/"
    assert (ultimo().usuario, ultimo().resultado, ultimo().detalle["motivo"]) == (
        "ana",
        "rechazado",
        "sin_segundo_factor",
    )


@pytest.mark.django_db
def test_sin_acr_configurado_no_se_exige(client, proveedor, segundo_factor, settings):
    segundo_factor("todos")
    settings.OIDC_ACR_SEGUNDO_FACTOR = ""
    assert entrar(client, proveedor)["Location"] == "/"
    assert "acr_values" not in proveedor.parametros


@pytest.mark.django_db
def test_la_politica_necesita_el_acr(settings):
    from parametros.secciones import Seguridad

    datos = {
        "intentos_usuario": 5,
        "intentos_direccion": 50,
        "espera_intentos": 15,
        "inactividad": 30,
        "duracion": 8,
        "segundo_factor": "gestion",
    }
    settings.OIDC_ACR_SEGUNDO_FACTOR = ""
    assert "segundo_factor" in Seguridad(datos).errors
    settings.OIDC_ACR_SEGUNDO_FACTOR = "segundo-factor"
    assert Seguridad(datos).is_valid()


def test_ldap_acceso_0_deja_el_directorio_fuera_de_la_aplicacion():
    orden = (
        "import configuracion.ajustes as a; print('usuarios.ldap.AccesoLDAP' in a.AUTHENTICATION_BACKENDS)"
    )
    resultados = []
    for valor in ("", "0"):
        r = subprocess.run(
            [sys.executable, "-c", orden],
            env=os.environ
            | {
                "LDAP_SERVIDOR": "ldaps://ldap",
                "LDAP_USUARIO": "cn=consulta",
                "LDAP_CLAVE": "x",
                "LDAP_BASE_USUARIOS": "ou=personas",
                "LDAP_BASE_GRUPOS": "ou=grupos",
                "LDAP_GRUPOS_USUARIO": "cn=usuarios,ou=grupos",
                "LDAP_ACCESO": valor,
            },
            capture_output=True,
            text=True,
            check=True,
        )
        resultados.append(r.stdout.strip())
    assert resultados == ["True", "False"]


@pytest.mark.django_db
def test_sin_directorio_una_cuenta_que_venia_de_el_no_conserva_los_tokens(settings):
    from usuarios.ldap import sigue_con_acceso
    from usuarios.roles import Rol

    settings.AUTH_LDAP_SERVER_URI = ""
    cuenta = Usuario.objects.create(username="antigua")
    cuenta.set_unusable_password()
    cuenta.save()
    cuenta.groups.create(name=Rol.USUARIO)
    assert not sigue_con_acceso(cuenta)
    local = Usuario.objects.create_user("local", password="clave-larga-de-prueba")
    local.groups.add(cuenta.groups.get())
    assert sigue_con_acceso(local)
