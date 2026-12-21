"""Ajustes de gunicorn en el contenedor. Se cambian con GUNICORN_CMD_ARGS en `.env`, que tiene prioridad sobre
este fichero (no sobre la línea de órdenes), por ejemplo "--workers=5 --threads=16"."""

import os

from nucleo import logs

bind = "0.0.0.0:8000"
# Con hilos, las subidas grandes no dejan esperando a las demás peticiones, como la consulta del progreso.
workers = 3
worker_class = "gthread"
threads = 8
# El plazo cubre la recepción de un lote grande por una red lenta.
timeout = 300
worker_tmp_dir = "/dev/shm"
# Sin el socket de control (gunicornc): el contenedor es de solo lectura y no se usa.
control_socket_disable = True
accesslog = "-"
# Sin la dirección IP, que registra el proxy, ni los parámetros de la dirección, que pueden llevar el nombre de
# una persona (el filtro de la auditoría). Las comprobaciones de salud que responden bien no se registran.
access_log_format = "%(m)s %(U)s %(s)s %(B)s %(M)sms"
# Las líneas, con el mismo formato que las de la aplicación y sin datos personales.
logconfig_dict = logs.configuracion(
    logs.nivel(os.environ.get("NIVEL_LOGS")), formato=logs.formato(os.environ.get("FORMATO_LOGS"))
)
