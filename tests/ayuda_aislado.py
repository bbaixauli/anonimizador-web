"""Funciones que se ejecutan en el proceso aislado durante los tests."""

import os


def eco(datos: bytes, **argumentos):
    return {"longitud": len(datos), "argumentos": argumentos}


def memoria(datos: bytes):
    return len(bytearray(4 * 1024**3))


def bucle(datos: bytes):
    while True:
        pass


def abortar(datos: bytes):
    os.abort()


def entorno(datos: bytes):
    return sorted(os.environ)


def escribir(datos: bytes, ruta: str):
    with open(ruta, "wb") as f:
        f.write(b"x" * 10000)
        f.flush()


def fichero(datos: bytes):
    return {"tamano": len(datos)}, datos[::-1]


def fallar(datos: bytes):
    raise ValueError(datos.decode())


def registrar(datos: bytes):
    import logging

    logging.getLogger("motor.prueba").warning("aviso del motor")
    logging.getLogger("biblioteca").warning("texto del documento")
    return 1
