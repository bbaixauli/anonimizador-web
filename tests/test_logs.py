import json
import logging
import logging.config
import runpy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from gunicorn.config import Config
from gunicorn.glogging import Logger

from nucleo import logs

RAIZ = Path(__file__).resolve().parent.parent


def registro(nombre, mensaje, args, nivel=logging.INFO):
    args = (args,) if isinstance(args, dict) else args  # como lo pasa logger.info(mensaje, dict)
    return logging.LogRecord(nombre, nivel, __file__, 1, mensaje, args, None)


@pytest.mark.parametrize(
    ("record", "se_ve"),
    [
        (registro("gunicorn.access", "%(U)s", {"U": "/salud/", "s": "200"}), False),
        (registro("gunicorn.access", "%(U)s", {"U": "/metricas/", "s": "200"}), False),
        (registro("gunicorn.access", "%(U)s", {"U": "/salud/", "s": "503"}), True),
        (registro("gunicorn.access", "%(U)s", {"U": "/trabajos/", "s": "200"}), True),
        (registro("celery.app.trace", "%(name)s", {"name": "t.periodica", "id": "1"}), False),
        (registro("celery.worker.strategy", "%(name)s", {"name": "t.periodica", "id": "1"}), False),
        (registro("celery.app.trace", "%(name)s", {"name": "t.procesar", "id": "1"}), True),
        (registro("celery.app.trace", "%(name)s", {"name": "t.periodica"}, logging.ERROR), True),
        (registro("celery.beat", "Sending due task %s (%s)", ("periodica", "t.periodica")), False),
        (registro("celery.beat", "beat: Starting...", ()), True),
    ],
)
def test_sin_rutina(record, se_ve):
    assert logs.SinRutina(periodicas=["t.periodica"]).filter(record) is se_ve


@pytest.mark.parametrize("nombre", ["django", "gunicorn.error", "gunicorn.access"])
def test_django_y_gunicorn_siguen_el_nivel(nombre):
    assert logs.configuracion("WARNING")["loggers"][nombre]["level"] == "WARNING"
    # Su DEBUG no sirve para diagnosticar.
    assert logs.configuracion("DEBUG")["loggers"][nombre]["level"] == "INFO"


@pytest.mark.django_db
def test_un_servidor_no_permitido_es_un_aviso(client, caplog):
    client.get("/", HTTP_HOST="otro.example")
    (r,) = [r for r in caplog.records if r.name == "django.security.DisallowedHost"]
    assert r.levelno == logging.WARNING and r.exc_info is None


def test_acceso_de_gunicorn(monkeypatch, capsys):
    monkeypatch.delenv("NIVEL_LOGS", raising=False)
    cfg = Config()
    for clave, valor in runpy.run_path(str(RAIZ / "gunicorn.conf.py")).items():
        if clave in cfg.settings:
            cfg.set(clave, valor)
    log = Logger(cfg)

    def acceso(ruta, estado="200 OK"):
        environ = {
            "REQUEST_METHOD": "GET",
            "RAW_URI": f"{ruta}?usuario=ana.ruiz",
            "PATH_INFO": ruta,
            "QUERY_STRING": "usuario=ana.ruiz",
            "SERVER_PROTOCOL": "HTTP/1.1",
            "REMOTE_ADDR": "10.1.2.3",
        }
        log.access(SimpleNamespace(status=estado, sent=5, headers=[]), [], environ, timedelta(milliseconds=7))

    try:
        acceso("/auditoria/")
        acceso("/salud/")
        acceso("/salud/", "503 Service Unavailable")
    finally:
        logging.config.dictConfig(settings.LOGGING)  # la de los demás tests
    lineas = [linea.split(" ", 1)[1] for linea in capsys.readouterr().err.splitlines()]
    assert lineas == [
        "INFO gunicorn.access: GET /auditoria/ 200 5 7ms",
        "INFO gunicorn.access: GET /salud/ 503 5 7ms",
    ]


def test_json(caplog):
    formato = logs.Json()
    logs.fijar(peticion="abc12345", documento="d1")
    try:
        try:
            raise ValueError("ana.ruiz@ejemplo.es")
        except ValueError:
            record = registro("trabajos.tareas", "falla %s con ana.ruiz@ejemplo.es", ("d1",), logging.WARNING)
            record.exc_info = __import__("sys").exc_info()
        logs.Contexto().filter(record)
    finally:
        logs.fijar()
    linea = json.loads(formato.format(record))
    assert linea["nivel"] == "WARNING" and linea["origen"] == "trabajos.tareas"
    assert linea["mensaje"] == "falla d1 con [dato oculto]"
    assert linea["traza"].endswith("ValueError") and "ana.ruiz" not in linea["traza"]
    assert (linea["peticion"], linea["documento"]) == ("abc12345", "d1")
    assert "+" in linea["hora"] or "-" in linea["hora"][10:]  # con la zona


def test_json_oculta_los_argumentos_de_celery():
    record = registro("celery.app.trace", "Task %(name)s raised: %(exc)s", {"name": "t", "exc": "Ana"})
    assert json.loads(logs.Json().format(record))["mensaje"] == "Task t raised: …"


@pytest.mark.parametrize(
    ("recibido", "igual"),
    [("0123456789abcdef0123456789abcdef", True), ("corto", False), ("con espacios 12345", False)],
)
@pytest.mark.django_db
def test_identificador_de_la_peticion(client, recibido, igual):
    r = client.get("/acceso/", HTTP_X_REQUEST_ID=recibido)
    assert (r["X-Request-ID"] == recibido) is igual and len(r["X-Request-ID"]) >= 8


@pytest.mark.django_db
def test_la_tarea_hereda_la_peticion(settings):
    from celery import shared_task

    from configuracion.celery import app

    @shared_task(name="prueba.contexto")
    def contexto(pk):
        return logs.contexto()

    app.conf.task_always_eager = True
    try:
        logs.fijar(peticion="abc12345")
        # En modo «eager» no hay mensaje ni cabeceras: se comprueba la publicación y la ejecución por separado.
        cabeceras = {}
        from celery import signals

        signals.before_task_publish.send(sender="prueba.contexto", headers=cabeceras)
        assert cabeceras == {"peticion": "abc12345"}
        r = contexto.apply(args=["d1"], headers={"peticion": "abc12345"}).get()
    finally:
        app.conf.task_always_eager = False
        logs.fijar()
    assert r["peticion"] == "abc12345" and r["tarea"] == "contexto"
    assert logs.contexto() == {}


def test_formato():
    assert logs.formato("") == "texto" and logs.formato(" JSON ") == "json"
    with pytest.raises(ValueError, match="FORMATO_LOGS"):
        logs.formato("xml")
