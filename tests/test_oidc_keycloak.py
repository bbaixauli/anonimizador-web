"""Acceso con el Keycloak de desarrollo (compose.override.yaml, --profile identidad), conectado al directorio de
prueba. Se salta si no responde, salvo con REQUIERE_KEYCLOAK."""

import html
import os
import re
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from django.core.cache import cache

from usuarios.models import Usuario
from usuarios.roles import Permiso

PUERTO = os.environ.get("PUERTO_KEYCLOAK", "8080")
EMISOR = f"http://keycloak.localhost:{PUERTO}/realms/anonimizador"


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


def entrar(client, usuario: str, clave: str = "desarrollo"):
    """Lo que hace el navegador: ir al proveedor, rellenar su formulario y volver."""
    r = client.get("/acceso/oidc/")
    with httpx.Client(timeout=10, follow_redirects=False) as navegador:
        pagina = navegador.get(r["Location"], follow_redirects=True)
        accion = html.unescape(
            re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', pagina.text)[1]
        )
        # Keycloak marca sus cookies como Secure; los navegadores las envían a localhost aunque sea por HTTP.
        cookies = "; ".join(f"{c.name}={c.value}" for c in navegador.cookies.jar)
        respuesta = navegador.post(
            accion,
            data={"username": usuario, "password": clave, "credentialId": ""},
            headers={"Cookie": cookies},
        )
    assert respuesta.status_code == 302, respuesta.text[:500]
    vuelta = urlparse(respuesta.headers["Location"])
    assert vuelta.path == "/acceso/oidc/vuelta/"
    return client.get(vuelta.path, {k: v[0] for k, v in parse_qs(vuelta.query).items()})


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
