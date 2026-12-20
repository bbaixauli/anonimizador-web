"""Ajustes de gunicorn en el contenedor. Se cambian con GUNICORN_CMD_ARGS en `.env`, que tiene prioridad sobre
este fichero (no sobre la línea de órdenes), por ejemplo "--workers=5 --threads=16"."""

bind = "0.0.0.0:8000"
# Con hilos, las subidas grandes no dejan esperando a las demás peticiones, como la consulta del progreso.
workers = 3
worker_class = "gthread"
threads = 8
# El plazo cubre la recepción de un lote grande por una red lenta.
timeout = 300
worker_tmp_dir = "/dev/shm"
accesslog = "-"
