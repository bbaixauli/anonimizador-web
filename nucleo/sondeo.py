"""Consulta periódica del estado mientras algo está en proceso, cada vez más espaciada mientras no cambia.

La página repite la consulta con la huella de lo que mostraba y el intervalo que usaba (cabeceras `X-Sondeo-*`).
Si la respuesta es igual, el siguiente intervalo es mayor, hasta `MAXIMO`; si cambia, vuelve a `MINIMO`.
"""

from hashlib import sha256

MINIMO, MAXIMO, FACTOR = 2, 15, 1.5  # segundos


def sondeo(request, estado) -> dict:
    """Huella de `estado` (cualquier valor con `repr` estable) e intervalo de la siguiente consulta."""
    huella = sha256(repr(estado).encode()).hexdigest()[:16]
    try:
        anterior = float(request.headers.get("X-Sondeo-Espera", MINIMO))
    except ValueError:
        anterior = MINIMO
    if request.headers.get("X-Sondeo-Huella") == huella:
        espera = min(MAXIMO, max(MINIMO, anterior * FACTOR))
    else:
        espera = MINIMO
    return {"huella": huella, "espera": round(espera, 1)}
