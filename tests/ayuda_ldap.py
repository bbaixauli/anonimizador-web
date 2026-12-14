"""Datos del LDAP de prueba de compose.override.yaml."""

import os

PUERTO = int(os.environ.get("PUERTO_LDAPS", "1636"))
BASE = "dc=ejemplo,dc=test"
SIN_PERMISO = "no tiene permiso"


def entrar(client, usuario, clave="desarrollo", **kw):
    return client.post("/acceso/", {"username": usuario, "password": clave}, **kw)
