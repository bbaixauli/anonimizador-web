"""Acceso con el Keycloak del perfil identidad (en desarrollo, compose.override.yaml), conectado al directorio de
prueba. Se salta si no responde, salvo con REQUIERE_KEYCLOAK."""

import hashlib
import hmac
import html
import os
import re
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from django.core.cache import cache

from parametros.valores import guardar
from usuarios.models import Usuario
from usuarios.roles import Permiso

PUERTO = os.environ.get("PUERTO_KEYCLOAK", "8080")
EMISOR = f"http://keycloak.localhost:{PUERTO}/identidad/realms/anonimizador"


@pytest.fixture
def keycloak(settings):
    try:
        httpx.get(f"{EMISOR}/.well-known/openid-configuration", timeout=5).raise_for_status()
    except httpx.HTTPError as e:
        if os.environ.get("REQUIERE_KEYCLOAK"):
            raise
        pytest.skip(f"no responde el Keycloak de prueba: {e}")
    settings.OIDC_EMISOR = EMISOR
    settings.OIDC_CLIENTE, settings.OIDC_SECRETO = "anonimizador", "desarrollo"
    settings.OIDC_AMBITOS = ["openid", "profile", "email"]
    settings.OIDC_RECLAMACION_USUARIO, settings.OIDC_RECLAMACION_GRUPOS = "preferred_username", "groups"
    settings.OIDC_GRUPOS_POR_ROL = {
        "usuario": {"anonimizador-usuarios"},
        "administrador": {"anonimizador-administradores"},
        "auditor": {"anonimizador-auditores"},
        "correspondencias": {"anonimizador-correspondencias"},
    }
    settings.AUTHENTICATION_BACKENDS = ["usuarios.oidc.AccesoOIDC"]
    # La dirección de vuelta registrada en el realm de desarrollo.
    settings.URL_PUBLICA = "http://localhost:8000"
    cache.clear()
    yield
    cache.clear()


class Navegador:
    """Lo que hace el navegador en las páginas de Keycloak. Keycloak marca sus cookies como Secure: los
    navegadores las envían a localhost aunque sea por HTTP, httpx no."""

    def __init__(self):
        self.http = httpx.Client(timeout=10, follow_redirects=False)
        self.cookies = {}

    def pedir(self, metodo: str, url: str, **datos) -> httpx.Response:
        while True:
            cabeceras = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}
            r = self.http.request(metodo, url, headers=cabeceras, **datos)
            for c in r.headers.get_list("set-cookie"):
                nombre, valor = c.split(";", 1)[0].split("=", 1)
                self.cookies[nombre] = valor
            destino = r.headers.get("location", "")
            if r.status_code not in (301, 302, 303) or "/acceso/oidc/vuelta/" in destino:
                return r
            metodo, url, datos = "GET", httpx.URL(url).join(destino), {}

    def enviar(self, pagina: httpx.Response, formulario: str, **campos) -> httpx.Response:
        etiqueta = re.search(rf'<form[^>]*id="{formulario}"[^>]*>', pagina.text)
        assert etiqueta, pagina.text[:2000]
        accion = re.search(r'action="([^"]+)"', etiqueta[0])[1]
        return self.pedir("POST", html.unescape(accion), data=campos)


def volver(client, respuesta: httpx.Response):
    assert respuesta.status_code == 302, respuesta.text[:500]
    vuelta = urlparse(respuesta.headers["Location"])
    assert vuelta.path == "/acceso/oidc/vuelta/"
    return client.get(vuelta.path, {k: v[0] for k, v in parse_qs(vuelta.query).items()})


def entrar(client, usuario: str, clave: str = "desarrollo", navegador=None):
    """Ir al proveedor, rellenar su formulario y volver."""
    navegador = navegador or Navegador()
    pagina = navegador.pedir("GET", client.get("/acceso/oidc/")["Location"])
    respuesta = navegador.enviar(pagina, "kc-form-login", username=usuario, password=clave, credentialId="")
    return volver(client, respuesta)


def totp(secreto: str) -> str:
    """El código de una aplicación de autenticación (RFC 6238), con el secreto del formulario de Keycloak."""
    resumen = hmac.new(secreto.encode(), (int(time.time()) // 30).to_bytes(8, "big"), hashlib.sha1).digest()
    desplazamiento = resumen[-1] & 15
    return f"{(int.from_bytes(resumen[desplazamiento : desplazamiento + 4], 'big') & 0x7FFFFFFF) % 10**6:06d}"


def sin_segundo_factor(usuario: str):
    """Borra en Keycloak el segundo factor que haya dado de alta una prueba anterior."""
    with httpx.Client(base_url=EMISOR.split("/realms/")[0], timeout=10) as http:
        token = http.post(
            "/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": "admin",
                "password": "desarrollo",
            },
        ).json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        cuentas = http.get(
            "/admin/realms/anonimizador/users", params={"username": usuario, "exact": "true"}
        ).json()
        for cuenta in cuentas:
            for credencial in http.get(f"/admin/realms/anonimizador/users/{cuenta['id']}/credentials").json():
                if credencial["type"] == "otp":
                    http.delete(
                        f"/admin/realms/anonimizador/users/{cuenta['id']}/credentials/{credencial['id']}"
                    )


@pytest.mark.django_db
def test_entra_con_keycloak_y_los_grupos_del_directorio(client, keycloak):
    r = entrar(client, "gestor")
    assert r["Location"] == "/"
    gestor = Usuario.objects.get(username="gestor")
    assert gestor.oidc_emisor == EMISOR and gestor.oidc_sujeto
    assert gestor.has_perm(Permiso.CREAR_TRABAJOS) and gestor.has_perm(Permiso.DESCARGAR_CORRESPONDENCIAS)
    assert not gestor.has_perm(Permiso.ADMINISTRAR)


@pytest.mark.django_db
def test_keycloak_sin_grupo_de_la_aplicacion(client, keycloak):
    assert entrar(client, "ajeno")["Location"] == "/acceso/"
    assert not Usuario.objects.filter(username="ajeno").exists()


@pytest.mark.django_db
def test_salir_cierra_la_sesion_en_keycloak(client, keycloak):
    entrar(client, "gestor")
    r = client.post("/salir/")
    assert r["Location"].startswith(f"{EMISOR}/protocol/openid-connect/logout?")
    # Con id_token_hint, Keycloak cierra su sesión y vuelve a la aplicación sin preguntar.
    respuesta = httpx.get(r["Location"], timeout=10)
    assert respuesta.status_code == 302, respuesta.text[:500]
    assert respuesta.headers["Location"] == "http://localhost:8000/acceso/"


@pytest.mark.django_db
def test_segundo_factor_solo_para_administracion_y_auditoria(client, keycloak, settings):
    settings.OIDC_ACR_SEGUNDO_FACTOR = "segundo-factor"
    guardar("seguridad", {"segundo_factor": "gestion"})
    # Sin rol de gestión, basta la contraseña.
    assert entrar(client, "gestor")["Location"] == "/"
    client.post("/salir/")

    sin_segundo_factor("auditor")
    navegador = Navegador()
    r = entrar(client, "auditor", navegador=navegador)
    # La aplicación vuelve a Keycloak pidiendo el segundo factor; con la sesión abierta allí, solo pide el código.
    assert parse_qs(urlparse(r["Location"]).query)["acr_values"] == ["segundo-factor"]
    pagina = navegador.pedir("GET", r["Location"])
    secreto = re.search(r'name="totpSecret" value="([^"]+)"', pagina.text)
    assert secreto, pagina.text[:2000]  # la primera vez, lo da de alta
    respuesta = navegador.enviar(
        pagina, "kc-totp-settings-form", totp=totp(secreto[1]), totpSecret=secreto[1], userLabel="prueba"
    )
    assert volver(client, respuesta)["Location"] == "/"
    assert client.get("/").status_code == 200
