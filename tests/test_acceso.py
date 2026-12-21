"""Acceso contra el LDAP de prueba: `docker compose up --detach --wait postgres ldap`."""

import logging
import os
import subprocess
import sys
import time

import ldap
import pytest
import redis
from ayuda_ldap import BASE, SIN_PERMISO, entrar
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.test import RequestFactory
from django_auth_ldap.backend import LDAPBackend
from django_auth_ldap.config import LDAPSearch, NestedMemberDNGroupType
from ldap.modlist import addModlist

from auditoria.models import Operacion, Registro
from nucleo.peticiones import direccion
from parametros.valores import guardar
from usuarios.sesion import ACTIVIDAD, INICIO

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]
SIN_TLS = f"ldap://127.0.0.1:{os.environ.get('PUERTO_LDAP', '1389')}"
NO_VALIDO = "no son correctos"
NO_DISPONIBLE = "no se puede comprobar"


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
    assert [g.name for g in u.groups.all()] == ["auditor"]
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
    for _ in range(6):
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
    assert [g.name for g in u.groups.all()] == ["auditor"]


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
    guardar("seguridad", {"intentos_usuario": 3, "intentos_direccion": 3})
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


def envejecer(client, clave, segundos):
    sesion = client.session
    sesion[clave] = time.time() - segundos
    sesion.save()


@pytest.mark.parametrize(("clave", "limite"), [(INICIO, 8 * 3600), (ACTIVIDAD, 30 * 60)])
def test_caducidad_de_la_sesion(client, settings, clave, limite):
    r = entrar(client, "usuario")
    assert not r.cookies[settings.SESSION_COOKIE_NAME]["max-age"]  # se borra al cerrar el navegador
    envejecer(client, clave, limite - 60)
    assert client.get("/").status_code == 200
    envejecer(client, clave, limite + 60)
    assert client.get("/").status_code == 302
    assert not dentro(client)


def test_la_actividad_prolonga_la_sesion(client):
    entrar(client, "usuario")
    envejecer(client, ACTIVIDAD, 25 * 60)
    client.get("/")
    assert time.time() - client.session[ACTIVIDAD] < 5


def test_los_limites_de_la_sesion_se_pueden_cambiar(client):
    entrar(client, "usuario")
    guardar("seguridad", {"inactividad": 5})
    envejecer(client, ACTIVIDAD, 6 * 60)
    assert client.get("/").status_code == 302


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
        ({"LDAP_BASE_GRUPOS": ""}, "falta la variable de entorno LDAP_BASE_GRUPOS"),
        ({"LDAP_GRUPOS_AUDITOR": "auditores"}, "LDAP_GRUPOS_AUDITOR contiene un DN incorrecto"),
        (
            {f"LDAP_GRUPOS_{r}": "" for r in ("USUARIO", "ADMINISTRADOR", "AUDITOR")},
            "qué grupos pueden entrar",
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


def _comprobar_ldap(*args, clave=None, monkeypatch=None):
    from io import StringIO

    from django.core.management import CommandError, call_command

    if clave is not None:
        monkeypatch.setattr("getpass.getpass", lambda _texto: clave)
    salida = StringIO()
    try:
        call_command("comprobar_ldap", *args, stdout=salida)
    except CommandError as e:
        return salida.getvalue(), str(e)
    return salida.getvalue(), ""


def test_comprobar_ldap_explica_por_que_no_entra(settings, monkeypatch):
    salida, error = _comprobar_ldap("usuario", "--clave", clave="desarrollo", monkeypatch=monkeypatch)
    assert not error and "Encontrada: uid=usuario" in salida and "Roles: usuario" in salida
    assert "la búsqueda de grupos los encuentra" in salida
    assert "La contraseña es correcta" in salida
    assert (
        "rechaza la contraseña"
        in _comprobar_ldap("usuario", "--clave", clave="otra", monkeypatch=monkeypatch)[1]
    )
    assert "No se encuentra a la persona" in _comprobar_ldap("inexistente")[1]
    filtro = settings.AUTH_LDAP_USER_SEARCH
    settings.AUTH_LDAP_USER_SEARCH = LDAPSearch(filtro.base_dn, filtro.scope, "(cn=%(user)s)")
    salida, error = _comprobar_ldap("usuario")
    assert "El filtro no busca por uid" in salida and error
    settings.AUTH_LDAP_USER_SEARCH = filtro
    salida, error = _comprobar_ldap("ajeno")
    assert not error and "No está en ningún grupo que dé acceso" in salida
    grupos = settings.AUTH_LDAP_GROUP_SEARCH
    settings.AUTH_LDAP_GROUP_SEARCH = LDAPSearch(grupos.base_dn, grupos.scope, "(objectClass=person)")
    salida, error = _comprobar_ldap("usuario")
    assert "LDAP_GRUPOS_USUARIO: el grupo «cn=anonimizador-usuarios" in salida
    assert "no cumple LDAP_FILTRO_GRUPOS" in salida and "Encontrada: uid=usuario" in salida
    settings.AUTH_LDAP_GROUP_SEARCH = LDAPSearch(f"ou=otros,{BASE}", grupos.scope, grupos.filterstr)
    error = _comprobar_ldap("usuario")[1]
    assert (
        f"LDAP_BASE_GRUPOS «ou=otros,{BASE}» no existe: el directorio solo encuentra hasta «{BASE}»" in error
    )
    settings.AUTH_LDAP_GROUP_SEARCH = grupos
    settings.AUTH_LDAP_SERVER_URI = "ldaps://127.0.0.1:1"
    assert "El directorio no responde: Can't contact LDAP server" in _comprobar_ldap("usuario")[1]
    assert not get_user_model().objects.exists()


@pytest.mark.parametrize(
    ("cambios", "mensaje"),
    [
        ({"NIVEL_LOGS": "mucho"}, "NIVEL_LOGS debe ser"),
        ({"CERTIFICADO_CA": "/no/existe.crt"}, "CERTIFICADO_CA no es un fichero"),
    ],
)
def test_no_arranca_con_logs_o_certificado_incorrectos(cambios, mensaje):
    test_no_arranca_con_una_configuracion_incorrecta(cambios, mensaje)


def test_logs_de_diagnostico():
    orden = (
        "import configuracion.ajustes as a; print(a.LOGGING['root']['level'], 'PIL' in a.LOGGING['loggers'])"
    )
    for nivel, esperado in (("", "INFO False"), ("debug", "DEBUG True")):
        r = subprocess.run(
            [sys.executable, "-c", orden],
            env=os.environ | {"NIVEL_LOGS": nivel},
            capture_output=True,
            text=True,
            check=True,
        )
        assert r.stdout.split("\n")[-2] == esperado


def test_quien_debe_usar_segundo_factor_no_entra_con_el_formulario(client, settings):
    settings.OIDC_ACR_SEGUNDO_FACTOR = "segundo-factor"
    guardar("seguridad", {"segundo_factor": "gestion"})
    r = entrar(client, "auditor")
    assert r.status_code == 200 and "debe entrar con segundo factor" in r.content.decode()
    assert not dentro(client)
    registro = Registro.objects.filter(operacion=Operacion.ENTRAR).latest("fecha")
    assert (registro.usuario, registro.detalle["motivo"]) == ("auditor", "segundo_factor")
    # Sin rol de gestión, la contraseña basta.
    assert entrar(client, "usuario")["Location"] == "/"
