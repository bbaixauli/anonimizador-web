import ssl

import ldap
import pytest
from ayuda_ldap import BASE, PUERTO
from django.core.cache import cache
from ldap.modlist import addModlist


@pytest.fixture(scope="session")
def certificado(tmp_path_factory):
    ruta = tmp_path_factory.mktemp("ldap") / "ca.crt"
    ruta.write_text(ssl.get_server_certificate(("127.0.0.1", PUERTO)))
    return str(ruta)


@pytest.fixture
def ldap_de_prueba(settings, certificado):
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
