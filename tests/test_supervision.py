"""Configuración del perfil supervision: reglas de los logs, panel de Grafana y entrada con el directorio."""

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
SUPERVISION = RAIZ / "docker" / "supervision"


def test_reglas_de_los_logs():
    texto = (SUPERVISION / "reglas-loki" / "alertas.yml").read_text()
    reglas = texto.split("- alert: ")[1:]
    nombres = [r.split("\n", 1)[0] for r in reglas]
    assert len(nombres) == 7 and len(nombres) == len(set(nombres))
    for regla in reglas:
        assert re.search(r"severity: (critical|warning) ", regla)
        assert re.search(r'summary: ".+"', regla)
        # Solo las etiquetas que pone Alloy.
        (expr,) = re.findall(r"expr: (.+)", regla)
        assert set(re.findall(r"(\w+)=~?\"", expr)) <= {"servicio", "nivel"}


def test_el_panel_usa_metricas_documentadas():
    panel = json.loads((SUPERVISION / "grafana" / "paneles" / "anonimizador.json").read_text())
    documentadas = set(re.findall(r"`(anonimizador_\w+)", (RAIZ / "docs" / "despliegue.md").read_text()))
    usadas = {
        m
        for p in panel["panels"]
        for o in p.get("targets", [])
        for m in re.findall(r"anonimizador_\w+", o["expr"])
    }
    assert usadas and usadas <= documentadas
    assert {p["datasource"]["uid"] for p in panel["panels"] if "datasource" in p} == {"prometheus", "loki"}


def ldap_toml(tmp_path, **entorno):
    destino = tmp_path / "ldap.toml"
    guion = (SUPERVISION / "grafana" / "arrancar.sh").read_text()
    guion = guion.replace("/tmp/ldap.toml", str(destino)).replace('exec /run.sh "$@"', "exit 0")
    r = subprocess.run(
        ["sh", "-c", guion],
        check=False,
        env={"PATH": "/usr/bin:/bin", **entorno},
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    return tomllib.loads(destino.read_text())["servers"][0] if destino.exists() else None


BASE = {
    "LDAP_SERVIDOR": "ldaps://ldap.ejemplo.es",
    "LDAP_USUARIO": "cn=consulta,dc=ejemplo,dc=es",
    "LDAP_BASE_USUARIOS": "ou=personas,dc=ejemplo,dc=es",
    "LDAP_BASE_GRUPOS": "ou=grupos,dc=ejemplo,dc=es",
    "LDAP_GRUPOS_ADMINISTRADOR": 'cn=admin,ou=grupos,dc=ejemplo,dc=es; cn=otro "x",dc=ejemplo,dc=es',
    "LDAP_GRUPOS_AUDITOR": "cn=auditoria,ou=grupos,dc=ejemplo,dc=es",
}


def test_grafana_entra_con_el_directorio(tmp_path):
    servidor = ldap_toml(tmp_path, **BASE)
    assert (servidor["host"], servidor["port"], servidor["use_ssl"], servidor["start_tls"]) == (
        "ldap.ejemplo.es",
        636,
        True,
        False,
    )
    assert servidor["bind_password"] == "$__env{LDAP_CLAVE}"
    assert servidor["search_filter"] == "(uid=%s)"
    assert servidor["group_search_filter"] == "(&(|(objectClass=groupOfNames)(objectClass=group))(member=%s))"
    assert [(g["group_dn"], g["org_role"], g["grafana_admin"]) for g in servidor["group_mappings"]] == [
        ("cn=admin,ou=grupos,dc=ejemplo,dc=es", "Admin", True),
        ('cn=otro "x",dc=ejemplo,dc=es', "Admin", True),
        ("cn=auditoria,ou=grupos,dc=ejemplo,dc=es", "Viewer", False),
    ]


@pytest.mark.parametrize(
    ("cambios", "esperado"),
    [
        ({"LDAP_SERVIDOR": "ldap://ldap:1389", "LDAP_STARTTLS": "1"}, {"port": 1389, "start_tls": True}),
        (
            {"LDAP_CLAVE_FILE": "/run/secrets/ldap_clave"},
            {"bind_password": "$__file{/run/secrets/ldap_clave}"},
        ),
        (
            {"LDAP_FILTRO_USUARIOS": "(&(objectClass=person)(sAMAccountName=%(user)s))"},
            {"search_filter": "(&(objectClass=person)(sAMAccountName=%s))"},
        ),
        (
            {"LDAP_GRUPOS_ANIDADOS": "1"},
            {
                "group_search_filter": "(&(|(objectClass=groupOfNames)(objectClass=group))"
                "(member:1.2.840.113556.1.4.1941:=%s))"
            },
        ),
        ({"LDAP_CERTIFICADO_CA": "/etc/ldap-ca.crt"}, {"root_ca_cert": "/etc/ldap-ca.crt"}),
    ],
)
def test_grafana_sigue_la_configuracion_del_directorio(tmp_path, cambios, esperado):
    servidor = ldap_toml(tmp_path, **(BASE | cambios))
    assert {k: servidor[k] for k in esperado} == esperado


def test_grafana_sin_directorio(tmp_path):
    assert ldap_toml(tmp_path) is None


def grafana_oidc(tmp_path, **entorno) -> dict:
    """Las variables GF_* con las que arrancaría Grafana. curl devuelve un descubrimiento de prueba."""
    binarios = tmp_path / "bin"
    binarios.mkdir()
    curl = binarios / "curl"
    curl.write_text(
        '#!/bin/sh\necho "$@" > ' + str(tmp_path / "curl.txt") + "\n"
        'echo \'{"issuer":"https://id.ejemplo.es/realms/org",'
        '"authorization_endpoint":"https:\\/\\/id.ejemplo.es\\/realms\\/org\\/auth",'
        '"token_endpoint":"https://id.ejemplo.es/realms/org/token",'
        '"userinfo_endpoint":"https://id.ejemplo.es/realms/org/userinfo",'
        '"end_session_endpoint":"https://id.ejemplo.es/realms/org/logout"}\'\n'
    )
    curl.chmod(0o755)
    guion = (SUPERVISION / "grafana" / "arrancar.sh").read_text()
    guion = guion.replace("/tmp/autoridades.pem", str(tmp_path / "autoridades.pem"))
    guion = guion.replace('exec /run.sh "$@"', "env; exit 0")
    r = subprocess.run(
        ["sh", "-c", guion],
        check=False,
        env={"PATH": f"{binarios}:/usr/bin:/bin", **entorno},
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    return dict(linea.split("=", 1) for linea in r.stdout.splitlines() if linea.startswith("GF_"))


OIDC = {
    "GRAFANA_OIDC_CLIENTE": "grafana",
    "GRAFANA_OIDC_SECRETO": "secreto",
    "OIDC_EMISOR": "https://id.ejemplo.es/realms/org/",
    "OIDC_GRUPOS_ADMINISTRADOR": "admins; o'tro",
    "OIDC_GRUPOS_AUDITOR": "auditoria",
    "GF_SERVER_ROOT_URL": "https://anonimizador.ejemplo.es/supervision/",
}


def test_grafana_entra_con_el_proveedor(tmp_path):
    gf = grafana_oidc(tmp_path, **BASE, **OIDC)
    assert gf["GF_AUTH_LDAP_ENABLED"] == "false" and gf["GF_AUTH_GENERIC_OAUTH_ENABLED"] == "true"
    assert gf["GF_AUTH_GENERIC_OAUTH_AUTH_URL"] == "https://id.ejemplo.es/realms/org/auth"
    assert gf["GF_AUTH_GENERIC_OAUTH_TOKEN_URL"] == "https://id.ejemplo.es/realms/org/token"
    assert gf["GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET"] == "secreto"
    assert gf["GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH"] == (
        "(contains(\"groups\"[*], 'admins') || contains(\"groups\"[*], 'o\\'tro')) && 'GrafanaAdmin' || "
        "(contains(\"groups\"[*], 'auditoria')) && 'Viewer'"
    )
    assert gf["GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_STRICT"] == "true"
    assert gf["GF_AUTH_SIGNOUT_REDIRECT_URL"] == (
        "https://id.ejemplo.es/realms/org/logout?client_id=grafana&post_logout_redirect_uri="
        "https%3A%2F%2Fanonimizador.ejemplo.es%2Fsupervision%2Flogin"
    )
    # El descubrimiento, con la autoridad de la organización si la hay.
    assert "--cacert" in (tmp_path / "curl.txt").read_text()
    assert (
        "https://id.ejemplo.es/realms/org/.well-known/openid-configuration"
        in (tmp_path / "curl.txt").read_text()
    )


def test_grafana_con_el_proveedor_y_el_secreto_en_un_fichero(tmp_path):
    cambios = {
        "GRAFANA_OIDC_SECRETO": "",
        "GRAFANA_OIDC_SECRETO_FILE": "/run/secrets/grafana_oidc_secreto",
        "OIDC_GRUPOS_ADMINISTRADOR": "",
        "OIDC_RECLAMACION_GRUPOS": "roles",
    }
    gf = grafana_oidc(tmp_path, **(OIDC | cambios))
    assert gf["GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET__FILE"] == "/run/secrets/grafana_oidc_secreto"
    assert "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET" not in gf
    assert (
        gf["GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH"] == "(contains(\"roles\"[*], 'auditoria')) && 'Viewer'"
    )
