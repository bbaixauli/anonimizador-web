"""Formato de los logs sin datos personales."""

import logging
import re
import traceback
from datetime import datetime

_DATOS = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"  # correo
    r"|(?<!\w)ES\d{2}(?:[ -]?\d{4}){5}(?!\w)"  # IBAN
    r"|(?<![\w-])[XYZxyz]?[ -]?\d{1,2}\.?\d{3}\.?\d{3}[ -]?[A-Za-z](?![\w-])"  # DNI y NIE
    r"|(?<![\w.-])(?:\+34[ -]?)?[6-9]\d{2}[ -]?\d{3}[ -]?\d{3}(?![\w.-])"  # teléfono
)


class SinDatos(logging.Formatter):
    """No escribe el mensaje de las excepciones, que puede incluir el texto que se estaba procesando.

    El filtro de datos con formato conocido es solo una segunda barrera: un nombre no se puede reconocer
    así, por lo que el código no debe registrar contenido en ningún caso.
    """

    def format(self, record):
        # Celery incluye en el mensaje la excepción y los argumentos de la tarea.
        if record.name.startswith("celery") and isinstance(record.args, dict):
            ocultos = {
                k: "…" for k in ("exc", "args", "kwargs", "return_value", "traceback") if k in record.args
            }
            record = logging.makeLogRecord(record.__dict__ | {"args": record.args | ocultos})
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


def configuracion(nivel: str, periodicas=()) -> dict:
    """La configuración de logging de Django, Celery y gunicorn."""
    diagnostico = nivel == "DEBUG"
    minimo = "INFO" if diagnostico else nivel  # el DEBUG de Django y gunicorn no sirve para diagnosticar
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "linea": {
                "()": "nucleo.logs.SinDatos",
                "format": "{asctime} {levelname} {name}: {message}",
                "style": "{",
            }
        },
        "filters": {
            "rutina": {"()": "nucleo.logs.SinRutina", "periodicas": list(periodicas)},
            "aviso": {"()": "nucleo.logs.Aviso"},
        },
        "handlers": {
            "consola": {
                "class": "logging.StreamHandler",
                "formatter": "linea",
                # Con DEBUG se ve todo.
                "filters": [] if diagnostico else ["rutina"],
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
