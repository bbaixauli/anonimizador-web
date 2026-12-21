"""Los secretos se pueden dar en ficheros (NOMBRE_FILE), como los secretos de Docker de compose.secretos.yaml."""

import os
import re
import subprocess
import sys
from pathlib import Path

from configuracion.ajustes import SECRETOS

RAIZ = Path(__file__).parent.parent


def ajustes(**entorno) -> subprocess.CompletedProcess:
    """Carga los ajustes en un proceso aparte con este entorno y escribe las claves que ha leído."""
    base = {
        k: v
        for k, v in os.environ.items()
        if k not in SECRETOS and not k.endswith("_FILE") and not k.startswith("LDAP_")
    }
    base.pop("DJANGO_SETTINGS_MODULE", None)
    orden = (
        "import configuracion.ajustes as a; "
        "print(a.SECRET_KEY, ','.join(a.CLAVES_CIFRADO), a.TOKEN_SUPERVISION, sep='|')"
    )
    return subprocess.run(
        [sys.executable, "-c", orden],
        cwd=RAIZ,
        env=base | entorno,
        capture_output=True,
        text=True,
        check=False,
    )


def test_leer_los_secretos_de_ficheros(tmp_path):
    (tmp_path / "clave").write_text("clave-del-fichero\n")
    (tmp_path / "cifrado").write_text("nueva,anterior\n")
    (tmp_path / "vacio").write_text("")
    r = ajustes(
        CLAVE_SECRETA_FILE=str(tmp_path / "clave"),
        CLAVES_CIFRADO_FILE=str(tmp_path / "cifrado"),
        CLAVE_SECRETA="",  # vacía, como la deja compose.yaml si no está en .env
        TOKEN_SUPERVISION_FILE=str(tmp_path / "vacio"),  # vacío: como si no se indicara
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "clave-del-fichero|nueva,anterior|"


def test_no_se_puede_dar_de_las_dos_formas(tmp_path):
    (tmp_path / "clave").write_text("x")
    r = ajustes(CLAVE_SECRETA="otra", CLAVE_SECRETA_FILE=str(tmp_path / "clave"))
    assert "CLAVE_SECRETA y CLAVE_SECRETA_FILE: indica solo uno de los dos" in r.stderr


def test_fichero_que_no_se_puede_leer(tmp_path):
    r = ajustes(CLAVE_SECRETA_FILE=str(tmp_path / "no-existe"))
    assert "no se puede leer CLAVE_SECRETA_FILE" in r.stderr
    assert str(tmp_path) not in r.stderr.splitlines()[-1]  # la ruta no aparece en el motivo


def test_compose_secretos_cubre_todos_los_secretos():
    texto = (RAIZ / "compose.secretos.yaml").read_text()
    definidos = set(re.findall(r"^  ([a-z0-9_]+): \{ file: \./secretos/\1 \}$", texto, re.MULTILINE))
    # Además de los de la aplicación, los que solo usan RustFS y Keycloak.
    otros = {"rustfs_raiz_secreto", "identidad_admin_clave", "grafana_oidc_secreto"}
    assert definidos == {s.lower() for s in SECRETOS} | otros
    for secreto in SECRETOS:
        assert re.search(rf"^\s+{secreto}_FILE: /run/secrets/[a-z0-9_]+", texto, re.MULTILINE), secreto
    # a la aplicación le llegan vacías (cuentan como no indicadas); quitarlas con !reset dentro del ancla no
    # funciona en Docker Compose 5.1, y así un valor olvidado en .env da error en vez de perderse sin aviso
    resets = set(re.findall(r"^\s+([A-Z0-9_]+): !reset null$", texto, re.MULTILINE))
    assert resets == {"POSTGRES_PASSWORD", "RUSTFS_SECRET_KEY"}  # solo en postgres y rustfs
