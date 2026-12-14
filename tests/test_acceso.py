"""Acceso contra el LDAP de prueba: `docker compose up --detach --wait postgres ldap`."""

import logging
import os
import ssl
import subprocess
import sys
import time

import ldap
import pytest
import redis
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.test import RequestFactory
from django_auth_ldap.backend import LDAPBackend
from django_auth_ldap.config import NestedMemberDNGroupType
from ldap.modlist import addModlist

from nucleo.peticiones import direccion
from usuarios.sesion import CLAVE

pytestmark = pytest.mark.django_db
PUERTO = int(os.environ.get("PUERTO_LDAPS", "1636"))
SIN_TLS = f"ldap://127.0.0.1:{os.environ.get('PUERTO_LDAP', '1389')}"
BASE = "dc=ejemplo,dc=test"
NO_VALIDO = "no son correctos"
SIN_PERMISO = "no tiene permiso"
NO_DISPONIBLE = "no se puede comprobar"


@pytest.fixture(scope="session")
def certificado(tmp_path_factory):
    ruta = tmp_path_factory.mktemp("ldap") / "ca.crt"
    ruta.write_text(ssl.get_server_certificate(("127.0.0.1", PUERTO)))
    return str(ruta)


@pytest.fixture(autouse=True)
def preparar(settings, certificado):
    opciones = dict(settings.AUTH_LDAP_CONNECTION_OPTIONS)
    del opciones[ldap.OPT_X_TLS_NEWCTX]
    settings.AUTH_LDAP_CONNECTION_OPTIONS = opciones | {
        ldap.OPT_X_TLS_CACERTFILE: certificado,
        ldap.OPT_X_TLS_NEWCTX: 0,
    }
    settings.SECURE_SSL_REDIRECT = False
    cache.clear()


@pytest.fixture
def directorio(certificado):
    """Conexión de administración al LDAP de prueba, con una persona temporal."""
    c = ldap.initialize(f"ldaps://127.0.0.1:{PUERTO}")
    c.set_option(ldap.OPT_X_TLS_CACERTFILE, certificado)
    c.set_option(ldap.OPT_X_TLS_NEWCTX, 0)
    c.simple_bind_s(f"cn=admin,{BASE}", "desarrollo")
    c.persona = f"uid=temporal,ou=personas,{BASE}"
    c.grupo = f"cn=anonimizador-usuarios,ou=grupos,{BASE}"
    datos = {
        "objectClass": ["inetOrgPerson"],
        "uid": ["temporal"],
        "cn": ["Temporal"],
        "givenName": ["Temporal"],
        "sn": ["Inicial"],
        "mail": ["temporal@ejemplo.test"],
        "userPassword": ["desarrollo"],
    }

    def borrar():
        try:
            c.modify_s(c.grupo, [(ldap.MOD_DELETE, "member", [c.persona.encode()])])
        except (ldap.NO_SUCH_ATTRIBUTE, ldap.NO_SUCH_OBJECT):
            pass
        try:
            c.delete_s(c.persona)
        except ldap.NO_SUCH_OBJECT:
            pass

    borrar()
    c.add_s(c.persona, addModlist({k: [v.encode() for v in vs] for k, vs in datos.items()}))
    c.modify_s(c.grupo, [(ldap.MOD_ADD, "member", [c.persona.encode()])])
    yield c
    borrar()
    c.unbind_s()


def entrar(client, usuario, clave="desarrollo", **kw):
    return client.post("/acceso/", {"username": usuario, "password": clave}, **kw)


def dentro(client) -> bool:
    return SESSION_KEY in client.session


def test_entra_y_se_copian_nombre_correo_y_grupos(client):
    r = client.get("/")
    assert r.status_code == 302 and r["Location"] == "/acceso/?next=/"
    assert entrar(client, "auditor")["Location"] == "/"
    u = get_user_model().objects.get()
    assert (u.username, u.first_name, u.last_name, u.email) == (
        "auditor",
        "Auditor",
        "de Prueba",
        "auditor@ejemplo.test",
    )
    assert [g.name for g in u.groups.all()] == ["anonimizador-auditores"]
    assert not u.is_staff and not u.is_superuser and not u.has_usable_password()
    assert "Auditor de Prueba" in client.get("/").content.decode()
    client.post("/salir/")
    assert client.get("/").status_code == 302


@pytest.mark.parametrize("starttls", [True, False])
def test_puerto_sin_tls(client, settings, starttls):
    settings.AUTH_LDAP_SERVER_URI = SIN_TLS
    settings.AUTH_LDAP_START_TLS = starttls
    entrar(client, "usuario")
    assert dentro(client)


@pytest.mark.parametrize("starttls", [True, False])
def test_un_certificado_desconocido_impide_el_acceso(client, settings, tmp_path, starttls):
    if starttls:
        settings.AUTH_LDAP_SERVER_URI = SIN_TLS
        settings.AUTH_LDAP_START_TLS = True
    otro = tmp_path / "otro.crt"
    orden = "openssl req -x509 -newkey rsa:2048 -nodes -subj /CN=otro -keyout /dev/null -out"
    subprocess.run([*orden.split(), str(otro)], check=True, capture_output=True)
    settings.AUTH_LDAP_CONNECTION_OPTIONS |= {ldap.OPT_X_TLS_CACERTFILE: str(otro)}
    assert NO_DISPONIBLE in entrar(client, "usuario").content.decode()
    assert not dentro(client)


@pytest.mark.parametrize(
    ("usuario", "clave", "mensaje"),
    [
        ("usuario", "otra", NO_VALIDO),
        ("inexistente", "desarrollo", NO_VALIDO),
        ("*", "desarrollo", NO_VALIDO),
        ("usuario)(uid=*", "desarrollo", NO_VALIDO),
        ("ajeno", "otra", NO_VALIDO),  # no se revela que la cuenta existe
        ("ajeno", "desarrollo", SIN_PERMISO),
        ("usuario", "", "Este campo es obligatorio"),
    ],
)
def test_rechazos(client, usuario, clave, mensaje):
    assert mensaje in entrar(client, usuario, clave).content.decode()
    assert not dentro(client) and not get_user_model().objects.exists()


def test_con_el_directorio_caido_se_avisa_y_no_cuentan_los_intentos(client, settings):
    uri, settings.AUTH_LDAP_SERVER_URI = settings.AUTH_LDAP_SERVER_URI, "ldaps://127.0.0.1:1"
    for _ in range(settings.INTENTOS_POR_USUARIO + 1):
        assert NO_DISPONIBLE in entrar(client, "usuario").content.decode()
    settings.AUTH_LDAP_SERVER_URI = uri
    entrar(client, "usuario")
    assert dentro(client)


def test_cuenta_de_consulta_mal_configurada(client, settings):
    settings.AUTH_LDAP_BIND_PASSWORD = "otra"
    assert NO_DISPONIBLE in entrar(client, "usuario").content.decode()


def test_cada_persona_tiene_una_sola_cuenta(client):
    for nombre in ("usuario", "USUARIO", " usuario "):
        entrar(client, nombre)
        assert dentro(client)
        client.post("/salir/")
    assert get_user_model().objects.count() == 1


def test_cada_acceso_actualiza_los_datos(client, directorio):
    entrar(client, "temporal")
    u = get_user_model().objects.get()
    client.post("/salir/")
    directorio.modify_s(directorio.persona, [(ldap.MOD_REPLACE, "sn", [b"Cambiado"])])
    otro = f"cn=anonimizador-auditores,ou=grupos,{BASE}"
    directorio.modify_s(otro, [(ldap.MOD_ADD, "member", [directorio.persona.encode()])])
    directorio.modify_s(directorio.grupo, [(ldap.MOD_DELETE, "member", [directorio.persona.encode()])])
    try:
        entrar(client, "temporal")
    finally:
        directorio.modify_s(otro, [(ldap.MOD_DELETE, "member", [directorio.persona.encode()])])
    u.refresh_from_db()
    assert u.last_name == "Cambiado"
    assert [g.name for g in u.groups.all()] == ["anonimizador-auditores"]


def test_sin_grupo_o_de_baja_ya_no_entra(client, directorio):
    entrar(client, "temporal")
    assert dentro(client)
    client.post("/salir/")
    directorio.modify_s(directorio.grupo, [(ldap.MOD_DELETE, "member", [directorio.persona.encode()])])
    assert SIN_PERMISO in entrar(client, "temporal").content.decode()
    directorio.delete_s(directorio.persona)
    assert NO_VALIDO in entrar(client, "temporal").content.decode()
    assert not dentro(client)


def test_grupos_anidados(client, directorio, settings):
    interno = f"cn=departamento,ou=grupos,{BASE}"
    datos = {
        "objectClass": [b"groupOfNames"],
        "cn": [b"departamento"],
        "member": [directorio.persona.encode()],
    }
    directorio.add_s(interno, addModlist(datos))
    directorio.modify_s(
        directorio.grupo,
        [
            (ldap.MOD_DELETE, "member", [directorio.persona.encode()]),
            (ldap.MOD_ADD, "member", [interno.encode()]),
        ],
    )
    try:
        assert SIN_PERMISO in entrar(client, "temporal").content.decode()
        settings.AUTH_LDAP_GROUP_TYPE = NestedMemberDNGroupType("member")
        entrar(client, "temporal")
        assert dentro(client)
    finally:
        directorio.modify_s(directorio.grupo, [(ldap.MOD_DELETE, "member", [interno.encode()])])
        directorio.delete_s(interno)


def test_desactivar_la_cuenta_cierra_la_sesion(client):
    entrar(client, "usuario")
    get_user_model().objects.update(is_active=False)
    assert client.get("/").status_code == 302
    assert "está desactivada" in entrar(client, "usuario").content.decode()


# --- Intentos


def test_bloqueo_por_usuario(client, settings):
    for nombre in ("usuario", "USUARIO", "usuário", "usu ario", "usuario"):
        entrar(client, nombre, "otra")
    assert "Espera 15 minutos" in entrar(client, "usuario").content.decode()
    assert not dentro(client)
    entrar(client, "auditor")  # los demás no quedan afectados
    assert dentro(client)


def test_un_acceso_correcto_olvida_los_fallos(client):
    for _ in range(3):
        for _ in range(4):
            entrar(client, "usuario", "otra")
        entrar(client, "usuario")
        assert dentro(client)
        client.post("/salir/")


def test_bloqueo_por_direccion(client, settings):
    settings.INTENTOS_POR_DIRECCION = 3
    for n in range(3):
        entrar(client, f"nombre{n}", "otra", headers={"x-forwarded-for": "203.0.113.1"})
    r = entrar(client, "usuario", headers={"x-forwarded-for": "198.51.100.1, 203.0.113.1"})
    assert "Demasiados intentos" in r.content.decode()
    entrar(client, "usuario", headers={"x-forwarded-for": "203.0.113.2"})
    assert dentro(client)


def test_sin_redis_no_se_entra(client, monkeypatch):
    def fallo(*_):
        raise redis.ConnectionError

    monkeypatch.setattr(cache, "add", fallo)
    assert NO_DISPONIBLE in entrar(client, "usuario").content.decode()
    assert not dentro(client)


@pytest.mark.parametrize(
    ("proxies", "cabecera", "esperada"),
    [
        (0, "203.0.113.1", "127.0.0.1"),
        (1, "198.51.100.1, 203.0.113.1", "203.0.113.1"),
        (2, "198.51.100.1, 203.0.113.1", "198.51.100.1"),
        (2, "203.0.113.1", "127.0.0.1"),
        (1, "no es una ip", "127.0.0.1"),
        (1, None, "127.0.0.1"),
    ],
)
def test_direccion(settings, proxies, cabecera, esperada):
    settings.PROXIES = proxies
    assert (
        direccion(RequestFactory().get("/", headers={"x-forwarded-for": cabecera} if cabecera else {}))
        == esperada
    )


# --- Sesión


def test_la_sesion_caduca_a_las_8_horas_aunque_haya_actividad(client):
    entrar(client, "usuario")
    sesion = client.session
    sesion[CLAVE] = time.time() - 8 * 3600 + 60
    sesion.save()
    assert client.get("/").status_code == 200
    sesion[CLAVE] -= 120
    sesion.save()
    assert client.get("/").status_code == 302
    assert not dentro(client)


def test_la_sesion_caduca_por_inactividad(client, settings):
    r = entrar(client, "usuario")
    assert client.session.get_expiry_age() == 30 * 60
    assert not r.cookies[settings.SESSION_COOKIE_NAME]["max-age"]  # se borra al cerrar el navegador


# --- Cuenta de emergencia


def test_cuenta_local_desactivada_por_defecto(client, settings):
    get_user_model().objects.create_superuser("emergencia", password="una clave muy larga")
    assert NO_VALIDO in entrar(client, "emergencia", "una clave muy larga").content.decode()


def test_cuenta_local_con_el_directorio_caido(client, settings):
    settings.AUTHENTICATION_BACKENDS = [
        "django.contrib.auth.backends.ModelBackend",
        *settings.AUTHENTICATION_BACKENDS,
    ]
    settings.AUTH_LDAP_SERVER_URI = "ldaps://127.0.0.1:1"
    get_user_model().objects.create_superuser("emergencia", password="una clave muy larga")
    entrar(client, "emergencia", "una clave muy larga")
    assert client.get("/").status_code == 200
    settings.AUTHENTICATION_BACKENDS = settings.AUTHENTICATION_BACKENDS[1:]
    assert client.get("/").status_code == 302  # al desactivarla se cierran sus sesiones


def test_el_directorio_no_da_acceso_a_la_cuenta_local(client):
    """Alguien con el mismo nombre en el directorio heredaría los permisos de la cuenta de emergencia."""
    get_user_model().objects.create_superuser("usuario", password="una clave muy larga")
    assert SIN_PERMISO in entrar(client, "usuario").content.decode()
    assert not dentro(client)


# --- Contraseñas y configuración


def test_las_contrasenas_no_se_guardan_ni_se_registran(client, caplog, directorio, settings):
    secreta = "Contrasena-Unica-123"
    directorio.modify_s(directorio.persona, [(ldap.MOD_REPLACE, "userPassword", [secreta.encode()])])
    caplog.set_level(logging.DEBUG)
    logging.getLogger("django_auth_ldap").setLevel(logging.DEBUG)
    entrar(client, "temporal", secreta)
    assert dentro(client)
    guardado = str(list(get_user_model().objects.values())) + str(dict(client.session))
    client.post("/salir/")
    entrar(client, "ajeno", secreta)
    settings.AUTH_LDAP_SERVER_URI = "ldaps://127.0.0.1:1"
    entrar(client, "temporal", secreta)
    assert "django_auth_ldap" in caplog.text
    assert secreta not in caplog.text + guardado + str(cache._cache)


@pytest.mark.parametrize(
    ("cambios", "mensaje"),
    [
        ({"LDAP_SERVIDOR": "ldap.ejemplo.test"}, "LDAP_SERVIDOR"),
        ({"LDAP_SERVIDOR": "ldaps://uno ldap://dos", "LDAP_STARTTLS": "1"}, "LDAP_STARTTLS"),
        ({"LDAP_GRUPOS_PERMITIDOS": ""}, "falta la variable de entorno LDAP_GRUPOS_PERMITIDOS"),
        ({"LDAP_GRUPOS_PERMITIDOS": "usuarios"}, "DN incorrecto"),
        ({"LDAP_GRUPOS_PERMITIDOS": "cn=a,ou=x;cn=a,ou=y"}, "mismo nombre"),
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


@pytest.mark.parametrize(
    ("servidor", "starttls", "avisa"),
    [
        ("ldap://ldap", "0", True),
        ("ldaps://uno ldap://dos", "0", True),
        ("ldap://ldap", "1", False),
        ("ldaps://ldap", "0", False),
        ("", "0", False),
    ],
)
def test_avisa_si_la_conexion_no_va_cifrada(servidor, starttls, avisa):
    r = subprocess.run(
        [sys.executable, "-c", "import configuracion.wsgi"],
        env=os.environ
        | {
            "LDAP_SERVIDOR": servidor,
            "LDAP_STARTTLS": starttls,
            "DJANGO_SETTINGS_MODULE": "configuracion.ajustes",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert ("NO ESTÁ CIFRADA" in r.stderr) == avisa


def test_solo_se_usa_el_acceso_propio(settings):
    """El de la biblioteca no comprueba los grupos."""
    assert settings.AUTHENTICATION_BACKENDS == ["usuarios.ldap.AccesoLDAP"]
    assert LDAPBackend.default_settings == {}
