"""Ajustes de los tests: los de producción, salvo lo que se sustituye al final."""

import os

os.environ["DEPURACION"] = "0"
os.environ["CLAVE_SECRETA"] = "solo-para-los-tests"
os.environ.setdefault("POSTGRES_PASSWORD", "desarrollo")
# Redis de compose.override.yaml, en una base de datos aparte: los tests la vacían.
os.environ.setdefault("REDIS_URL", f"redis://127.0.0.1:{os.environ.get('PUERTO_REDIS', '6379')}/15")
os.environ["ACCESO_LOCAL"] = "0"
os.environ["CLAVES_CIFRADO"] = "solo-para-los-tests-sin-ningun-valor-real"
# LDAP de prueba de compose.override.yaml
os.environ |= {
    "LDAP_SERVIDOR": f"ldaps://127.0.0.1:{os.environ.get('PUERTO_LDAPS', '1636')}",
    "LDAP_STARTTLS": "0",
    "LDAP_USUARIO": "cn=consulta,dc=ejemplo,dc=test",
    "LDAP_CLAVE": "desarrollo",
    "LDAP_BASE_USUARIOS": "ou=personas,dc=ejemplo,dc=test",
    "LDAP_BASE_GRUPOS": "ou=grupos,dc=ejemplo,dc=test",
    "LDAP_GRUPOS_USUARIO": "cn=anonimizador-usuarios,ou=grupos,dc=ejemplo,dc=test",
    "LDAP_GRUPOS_ADMINISTRADOR": "cn=anonimizador-administradores,ou=grupos,dc=ejemplo,dc=test",
    "LDAP_GRUPOS_AUDITOR": "cn=anonimizador-auditores,ou=grupos,dc=ejemplo,dc=test",
    "LDAP_GRUPOS_CORRESPONDENCIAS": "cn=anonimizador-correspondencias,ou=grupos,dc=ejemplo,dc=test",
}

# El contenido va a PostgreSQL salvo que se indique ALMACEN_S3_URL: con la del RustFS de compose.override.yaml
# (http://127.0.0.1:9000, ALMACEN_S3_CLAVE=desarrollo, ALMACEN_S3_SECRETO=solo-desarrollo) se pueden pasar todos
# los tests con el almacén de objetos. Los de tests/test_almacen.py lo usan siempre.
os.environ.setdefault("ALMACEN_S3_URL", "")
os.environ.setdefault("ALMACEN_S3_BUCKET", "pruebas")

from .ajustes import *

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # Los tests no ejecutan collectstatic.
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

SECURE_SSL_REDIRECT = False  # el servidor de los tests con navegador no usa HTTPS
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
