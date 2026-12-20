"""Lo que hay guardado de un contenido, esté en la base de datos o en el almacén de objetos."""

from trabajos import almacen


def guardado(contenido) -> bytes:
    if contenido.clave:
        return almacen.requerido().leer(contenido.clave)
    return bytes(contenido.datos)
