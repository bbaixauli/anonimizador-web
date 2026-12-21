"""Las variables de entorno: las que lee la aplicación llegan a los contenedores y `.env.example` las recoge."""

import re
from pathlib import Path

RAIZ = Path(__file__).parent.parent
LEE = re.compile(r'os\.environ(?:\.get\(|\[)"([A-Z][A-Z0-9_]+)"')
USA = re.compile(r"\$\{([A-Z][A-Z0-9_]*)")
CLAVE = re.compile(r"^\s+([A-Z][A-Z0-9_]*):", re.MULTILINE)
EJEMPLO = re.compile(r"^#?([A-Z][A-Z0-9_]*)=", re.MULTILINE)

# Las que no vienen de `.env`: las fija compose.yaml o compose.override.yaml, o solo sirven fuera de Docker.
FIJAS = {"DEPURACION", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "REDIS_URL"}
FIJAS |= {"CARPETA_TEMPORAL", "DIRECTORIO_ESTATICOS"}


def leer(nombre: str) -> str:
    return (RAIZ / nombre).read_text()


def leidas() -> set[str]:
    return set(LEE.findall(leer("configuracion/ajustes.py")))


def test_lo_que_lee_la_aplicacion_llega_a_los_contenedores():
    pasadas = set(CLAVE.findall(leer("compose.yaml")))
    assert leidas() - FIJAS - pasadas == set()


def test_gunicorn_admite_sus_ajustes_en_el_entorno():
    # Los argumentos de la línea de órdenes tienen prioridad sobre GUNICORN_CMD_ARGS: van en gunicorn.conf.py.
    assert re.search(r'^CMD \["gunicorn", "configuracion\.wsgi"\]$', leer("Dockerfile"), re.MULTILINE)
    assert "GUNICORN_CMD_ARGS:" in leer("compose.yaml")


def test_el_ejemplo_recoge_todas_las_variables_y_solo_esas():
    usadas = set(USA.findall(leer("compose.yaml") + leer("compose.override.yaml")))
    usadas.discard("COMPOSE_PROJECT_NAME")  # la pone Compose
    ejemplo = EJEMPLO.findall(leer(".env.example"))
    assert len(ejemplo) == len(set(ejemplo)), "variables repetidas"
    assert usadas - set(ejemplo) == set(), "faltan en .env.example"
    assert set(ejemplo) - usadas == set(), "están en .env.example, pero no se usan"


def test_las_variables_estan_en_la_referencia():
    referencia = leer("docs/despliegue.md").split("## Variables de entorno", 1)[1].split("\n## ", 1)[0]
    documentadas = set(re.findall(r"`([A-Z][A-Z0-9_]+)`", referencia))
    assert set(EJEMPLO.findall(leer(".env.example"))) - documentadas == set()
