import os

from celery import Celery

from nucleo import logs

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "configuracion.ajustes")

app = Celery("anonimizador")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
logs.conectar_celery()
