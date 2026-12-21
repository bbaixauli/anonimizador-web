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
