"""Formato de los logs sin datos personales."""

import logging
import re
import traceback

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

    def formatException(self, ei):
        lineas, e = [], ei[1]
        while e is not None:
            lineas.append("".join(traceback.format_tb(e.__traceback__)) + type(e).__name__)
            e = e.__cause__ or (None if e.__suppress_context__ else e.__context__)
        return "\n".join(reversed(lineas))
