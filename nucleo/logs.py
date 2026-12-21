"""Formato de los logs sin datos personales."""

import json
import logging
import re
import traceback
import uuid
from contextvars import ContextVar
from datetime import datetime

_DATOS = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"  # correo
    r"|(?<!\w)ES\d{2}(?:[ -]?\d{4}){5}(?!\w)"  # IBAN
    r"|(?<![\w-])[XYZxyz]?[ -]?\d{1,2}\.?\d{3}\.?\d{3}[ -]?[A-Za-z](?![\w-])"  # DNI y NIE
    r"|(?<![\w.-])(?:\+34[ -]?)?[6-9]\d{2}[ -]?\d{3}[ -]?\d{3}(?![\w.-])"  # teléfono
)


def _sin_argumentos(record):
    """Celery incluye en el mensaje la excepción y los argumentos de la tarea: se ocultan."""
    if record.name.startswith("celery") and isinstance(record.args, dict):
        ocultos = {k: "…" for k in ("exc", "args", "kwargs", "return_value", "traceback") if k in record.args}
        record = logging.makeLogRecord(record.__dict__ | {"args": record.args | ocultos})
    return record


class SinDatos(logging.Formatter):
    """No escribe el mensaje de las excepciones, que puede incluir el texto que se estaba procesando.

    El filtro de datos con formato conocido es solo una segunda barrera: un nombre no se puede reconocer
    así, por lo que el código no debe registrar contenido en ningún caso.
    """

    def format(self, record):
        record = _sin_argumentos(record)
        record.exc_text = None
        texto = super().format(record)
        record.exc_text = None
        return _DATOS.sub("[dato oculto]", texto)

    def formatTime(self, record, datefmt=None):
        # Con la zona: gunicorn arranca en UTC y Django pasa después a TIME_ZONE.
        return datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds")

    def formatException(self, ei):
        lineas, e = [], ei[1]
        while e is not None:
            lineas.append("".join(traceback.format_tb(e.__traceback__)) + type(e).__name__)
            e = e.__cause__ or (None if e.__suppress_context__ else e.__context__)
        return "\n".join(reversed(lineas))


class Json(SinDatos):
    """Una línea JSON por registro, con la traza en un campo y el contexto: para Loki u otra plataforma."""

    def format(self, record):
        record = _sin_argumentos(record)
        linea = {
            "hora": self.formatTime(record),
            "nivel": record.levelname,
            "origen": record.name,
            "mensaje": _DATOS.sub("[dato oculto]", record.getMessage()),
        }
        if record.exc_info:
            linea["traza"] = _DATOS.sub("[dato oculto]", self.formatException(record.exc_info))
        linea.update(getattr(record, "contexto", None) or {})
        return json.dumps(linea, ensure_ascii=False, default=str)


# Lo que se está haciendo: la petición, la tarea y el documento. Lo añade a cada registro el filtro Contexto.
_contexto: ContextVar[dict | None] = ContextVar("contexto_logs", default=None)


def fijar(**campos) -> None:
    """Sustituye el contexto de los registros siguientes. Sin campos, lo vacía."""
    _contexto.set({k: str(v) for k, v in campos.items() if v})


def contexto() -> dict:
    return _contexto.get() or {}


class Contexto(logging.Filter):
    def filter(self, record):
        record.contexto = contexto()
        return True


_ID_PETICION = re.compile(r"[A-Za-z0-9-]{8,64}")


class Peticion:
    """Identifica cada petición en los logs con el X-Request-ID del proxy, o uno nuevo, y lo devuelve en la
    respuesta. Las tareas que encola lo heredan."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        recibido = request.headers.get("X-Request-ID", "")
        peticion = recibido if _ID_PETICION.fullmatch(recibido) else uuid.uuid4().hex
        # Sin vaciarlo al terminar: gunicorn registra el acceso después, en el mismo hilo.
        fijar(peticion=peticion)
        respuesta = self.get_response(request)
        respuesta["X-Request-ID"] = peticion
        return respuesta


# Tareas cuyo primer argumento es el documento.
_DE_DOCUMENTO = {"trabajos.tareas.validar", "trabajos.tareas.procesar"}


def conectar_celery() -> None:
    """Lleva la petición a las tareas que encola y fija el contexto mientras se ejecuta cada una."""
    from celery import signals

    @signals.before_task_publish.connect(weak=False)
    def _publicar(headers=None, **_):
        if headers is not None and (peticion := contexto().get("peticion")):
            headers["peticion"] = peticion

    @signals.task_prerun.connect(weak=False)
    def _empezar(task_id=None, task=None, args=(), **_):
        # El worker pone las cabeceras como atributos; `apply`, en `headers`.
        peticion = getattr(task.request, "peticion", None) or (task.request.headers or {}).get("peticion")
        fijar(
            tarea=task.name.rsplit(".", 1)[-1],
            id_tarea=task_id,
            peticion=peticion,
            documento=args[0] if task.name in _DE_DOCUMENTO and args else None,
        )

    @signals.task_postrun.connect(weak=False)
    def _terminar(**_):
        fijar()


# Bibliotecas que con DEBUG solo añadirían ruido: se quedan en INFO.
RUIDOSOS = ("PIL", "fontTools", "kombu", "amqp", "celery", "asyncio", "urllib3", "multipart", "django.db")
# Direcciones que se consultan cada pocos segundos: la comprobación de salud y las métricas.
RUTINA_HTTP = ("/salud/", "/salud/servicios/", "/metricas/")


class SinRutina(logging.Filter):
    """Quita lo que se repite sin novedad: las comprobaciones de salud y las tareas periódicas que terminan bien.

    Si fallan, se ven: solo se quitan las líneas de nivel INFO o menor con una respuesta correcta.
    """

    def __init__(self, periodicas=()):
        super().__init__()
        self.periodicas = set(periodicas)

    def filter(self, record):
        if record.levelno > logging.INFO:
            return True
        args = record.args
        if record.name == "gunicorn.access" and isinstance(args, dict):
            return not (args.get("U") in RUTINA_HTTP and str(args.get("s", "")).startswith(("2", "3")))
        if record.name in ("celery.app.trace", "celery.worker.strategy") and isinstance(args, dict):
            return args.get("name") not in self.periodicas
        if record.name == "celery.beat" and isinstance(args, tuple):
            return not self.periodicas.intersection(map(str, args))
        return True


class Aviso(logging.Filter):
    """Registra como aviso, sin la traza, lo que la biblioteca registra como error, como las peticiones con un
    nombre de servidor no permitido: son robots que prueban la dirección, no un fallo de la aplicación."""

    def filter(self, record):
        if record.levelno > logging.WARNING:
            record.levelno, record.levelname = logging.WARNING, "WARNING"
        record.exc_info = record.exc_text = None
        return True


def configuracion(nivel: str, periodicas=(), formato: str = "texto") -> dict:
    """La configuración de logging de Django, Celery y gunicorn. `formato`: texto o json."""
    diagnostico = nivel == "DEBUG"
    minimo = "INFO" if diagnostico else nivel  # el DEBUG de Django y gunicorn no sirve para diagnosticar
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "linea": {
                "()": "nucleo.logs.Json" if formato == "json" else "nucleo.logs.SinDatos",
                "format": "{asctime} {levelname} {name}: {message}",
                "style": "{",
            }
        },
        "filters": {
            "rutina": {"()": "nucleo.logs.SinRutina", "periodicas": list(periodicas)},
            "aviso": {"()": "nucleo.logs.Aviso"},
            "contexto": {"()": "nucleo.logs.Contexto"},
        },
        "handlers": {
            "consola": {
                "class": "logging.StreamHandler",
                "formatter": "linea",
                # Con DEBUG se ve todo.
                "filters": ["contexto"] if diagnostico else ["contexto", "rutina"],
            }
        },
        "root": {"handlers": ["consola"], "level": nivel},
        "loggers": {
            # Sustituye los manejadores de Django para no repetir las líneas ni enviar errores por correo.
            "django": {"handlers": [], "level": minimo, "propagate": True},
            "django.security.DisallowedHost": {"filters": ["aviso"]},
            # gunicorn configura sus propios manejadores: se sustituyen por el de la aplicación.
            "gunicorn.error": {"handlers": ["consola"], "level": minimo, "propagate": False},
            "gunicorn.access": {"handlers": ["consola"], "level": minimo, "propagate": False},
            # Con DEBUG, el detalle que sirve para diagnosticar: la búsqueda en el directorio y las conexiones
            # salientes (proxy, TLS). El resto de bibliotecas solo añadiría ruido.
            **{n: {"level": "INFO"} for n in RUIDOSOS if diagnostico},
            "pikepdf": {"level": "WARNING"},  # avisa al cargarse en cada proceso
        },
    }


def nivel(valor: str | None) -> str:
    """El nivel de NIVEL_LOGS, INFO si está vacío. Lanza ValueError si no es válido."""
    nivel = (valor or "").strip().upper() or "INFO"
    if nivel not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise ValueError("NIVEL_LOGS debe ser DEBUG, INFO, WARNING o ERROR")
    return nivel


def formato(valor: str | None) -> str:
    """El formato de FORMATO_LOGS, texto si está vacío. Lanza ValueError si no es válido."""
    formato = (valor or "").strip().lower() or "texto"
    if formato not in ("texto", "json"):
        raise ValueError("FORMATO_LOGS debe ser texto o json")
    return formato
