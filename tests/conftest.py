import os
import socket
import ssl
import struct
import threading

import ldap
import pytest
from ayuda_ldap import BASE, PUERTO
from ayuda_web import entrar_en
from django.core.cache import cache
from ldap.modlist import addModlist
from playwright.sync_api import sync_playwright


@pytest.fixture(scope="session")
def certificado(tmp_path_factory):
    ruta = tmp_path_factory.mktemp("ldap") / "ca.crt"
    ruta.write_text(ssl.get_server_certificate(("127.0.0.1", PUERTO)))
    return str(ruta)


CUENTA_PRUEBA = "anonimizador_app_prueba"


@pytest.fixture(autouse=True)
def cuenta_de_prueba(monkeypatch):
    """`permisos_bd` usa otra cuenta de base de datos. Las cuentas son de todo el servidor PostgreSQL, que en local es
    el mismo de la aplicación de Docker Compose: con la de verdad, cambiaría su contraseña y la dejaría sin acceso
    (#179)."""
    from nucleo.management.commands import permisos_bd

    monkeypatch.setattr(permisos_bd, "CUENTA", CUENTA_PRUEBA)
    return CUENTA_PRUEBA


@pytest.fixture(autouse=True)
def comprobar_al_momento(monkeypatch):
    """La comprobación de los ficheros subidos se ejecuta al confirmar la transacción, sin Celery."""
    from trabajos.tareas import validar

    monkeypatch.setattr(validar, "apply_async", lambda args, **kw: validar(*args))


@pytest.fixture(scope="session")
def bucket_de_prueba():
    """Un bucket nuevo en el RustFS de compose.override.yaml para esta ejecución, que se borra al acabar."""
    import uuid

    from trabajos import almacen

    url = f"http://127.0.0.1:{os.environ.get('PUERTO_RUSTFS', '9000')}"
    s3 = almacen.S3(url, f"pruebas-{uuid.uuid4().hex[:12]}", "desarrollo", "solo-desarrollo", "us-east-1")
    try:
        s3.preparar()
    except almacen.ErrorAlmacen as e:
        if os.environ.get("REQUIERE_ALMACEN"):
            raise
        pytest.skip(f"no responde el RustFS de prueba: {e}")
    yield s3
    claves = [o["Key"] for o in s3.cliente.list_objects_v2(Bucket=s3.bucket).get("Contents", [])]
    s3.borrar(claves)
    s3.cliente.delete_bucket(Bucket=s3.bucket)


@pytest.fixture
def con_almacen(settings, bucket_de_prueba):
    """El contenido se guarda en el bucket de prueba, que empieza vacío."""
    s3 = bucket_de_prueba
    settings.ALMACEN_S3_URL = s3.cliente.meta.endpoint_url
    settings.ALMACEN_S3_BUCKET = s3.bucket
    settings.ALMACEN_S3_CLAVE, settings.ALMACEN_S3_SECRETO = "desarrollo", "solo-desarrollo"
    s3.borrar([o["Key"] for o in s3.cliente.list_objects_v2(Bucket=s3.bucket).get("Contents", [])])
    return s3


@pytest.fixture
def clamd(settings):
    """Servidor que imita a clamd y responde lo que se le indique: unos bytes, o una función de lo recibido."""
    estado = {"respuesta": b"stream: OK\0", "recibido": b""}
    servidor = socket.create_server(("127.0.0.1", 0))

    def atender():
        while True:
            try:
                conexion, _ = servidor.accept()
            except OSError:
                return
            with conexion:
                assert conexion.recv(10) == b"zINSTREAM\0"
                recibido = b""
                while True:
                    (n,) = struct.unpack(">I", conexion.recv(4, socket.MSG_WAITALL))
                    if not n:
                        break
                    recibido += conexion.recv(n, socket.MSG_WAITALL)
                estado["recibido"] = recibido
                respuesta = estado["respuesta"]
                conexion.sendall(respuesta(recibido) if callable(respuesta) else respuesta)

    threading.Thread(target=atender, daemon=True).start()
    settings.CLAMAV = f"127.0.0.1:{servidor.getsockname()[1]}"
    yield estado
    servidor.close()


@pytest.fixture(autouse=True)
def apariencia_por_defecto():
    """La apariencia y la lista de modelos se guardan en la caché, que sobrevive a la base de datos de cada test."""
    cache.delete_many(["apariencia", "modelos_litellm"])
    yield
    cache.delete_many(["apariencia", "modelos_litellm"])


@pytest.fixture
def ldap_de_prueba(settings, certificado):
    opciones = dict(settings.AUTH_LDAP_CONNECTION_OPTIONS)
    del opciones[ldap.OPT_X_TLS_NEWCTX]
    settings.AUTH_LDAP_CONNECTION_OPTIONS = opciones | {
        ldap.OPT_X_TLS_CACERTFILE: certificado,
        ldap.OPT_X_TLS_NEWCTX: 0,
    }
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


@pytest.fixture(scope="module")
def navegador():
    """Se cierra al acabar el módulo: su bucle de eventos impediría usar otro en los demás tests."""
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
    with sync_playwright() as p:
        yield p.chromium.launch()
    del os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]


@pytest.fixture
def web(navegador, live_server, settings):
    settings.SESSION_COOKIE_SECURE = settings.CSRF_COOKIE_SECURE = False
    page = navegador.new_context(locale="es-ES").new_page()
    page.set_default_timeout(5000)
    errores = []
    page.on("pageerror", errores.append)
    page.on("console", lambda m: errores.append(m.text) if "Content Security" in m.text else None)
    page.ir = lambda ruta: page.goto(live_server.url + ruta)
    yield page
    page.context.close()
    assert not errores


@pytest.fixture
def dentro(web):
    entrar_en(web, "usuario")
    return web
