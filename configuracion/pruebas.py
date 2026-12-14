"""Ajustes de los tests: los mismos que en producción, salvo una clave sin valor."""

import os

os.environ["DEPURACION"] = "0"
os.environ["CLAVE_SECRETA"] = "solo-para-los-tests"
os.environ.setdefault("POSTGRES_PASSWORD", "desarrollo")

from .ajustes import *

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Los tests no ejecutan collectstatic.
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
