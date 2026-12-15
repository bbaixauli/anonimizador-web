"""Lectura de términos desde un fichero de texto o CSV, con un informe de lo que no se ha podido usar."""

import csv
import io
from dataclasses import dataclass, field

from django.utils.translation import gettext as _

from motor.localizar import simplificar

MAXIMO_TERMINO = 200
MAXIMO_TERMINOS = 5000
# Palabras que aparecen en casi cualquier documento: exceptuarlas deja visibles datos que sí lo son.
GENERICAS = {
    "don", "dona", "sr", "sra", "senor", "senora", "calle", "avenida", "plaza", "numero", "dni", "nif", "telefono",
    "correo", "fecha", "nombre", "apellidos", "domicilio", "juan", "jose", "maria", "antonio", "manuel", "carmen",
    "garcia", "rodriguez", "gonzalez", "fernandez", "lopez", "martinez", "sanchez", "perez", "martin", "gomez",
    "espana", "madrid", "barcelona", "valencia", "sevilla",
}  # fmt: skip


@dataclass
class Informe:
    terminos: list[str] = field(default_factory=list)
    duplicados: int = 0
    errores: list[str] = field(default_factory=list)


def leer_fichero(datos: bytes, nombre: str) -> list[str]:
    """Una línea de texto o la primera celda de cada fila del CSV. Admite UTF-8 y la codificación de Excel."""
    try:
        texto = datos.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = datos.decode("cp1252", errors="replace")
    if not nombre.lower().endswith(".csv"):
        return texto.splitlines()
    try:
        dialecto = csv.Sniffer().sniff(texto[:5000], delimiters=";,\t")
    except csv.Error:
        dialecto = csv.excel
    filas = [next((c for c in fila if c.strip()), "") for fila in csv.reader(io.StringIO(texto), dialecto)]
    if filas and simplificar(filas[0])[0] in ("termino", "terminos", "excepcion", "excepciones", "palabra"):
        filas = filas[1:]  # cabecera
    return filas


def depurar(lineas: list[str], existentes: list[str] = ()) -> Informe:
    """Quita repetidos, sin distinguir mayúsculas, tildes ni espacios, y rechaza lo que no sirve."""
    informe, vistos = Informe(), {simplificar(t)[0] for t in existentes}
    for n, linea in enumerate(lineas, 1):
        termino = " ".join(linea.split())
        if not termino:
            continue
        clave = simplificar(termino)[0]
        if len(termino) > MAXIMO_TERMINO:
            informe.errores.append(_("Línea %(n)s: más de %(m)s caracteres.") % {"n": n, "m": MAXIMO_TERMINO})
        elif not clave:
            informe.errores.append(_("Línea %(n)s: no contiene letras ni cifras.") % {"n": n})
        elif clave in vistos:
            informe.duplicados += 1
        elif len(vistos) >= MAXIMO_TERMINOS:
            informe.errores.append(_("Se ha superado el máximo de %(m)s términos.") % {"m": MAXIMO_TERMINOS})
            break
        else:
            vistos.add(clave)
            informe.terminos.append(termino)
    return informe


def genericos(terminos: list[str], completa: bool) -> list[str]:
    """Los que conviene revisar: muy cortos, muy frecuentes o, si no hace falta coincidencia completa, breves."""
    minimo = 4 if completa else 6
    return [t for t in terminos if len(simplificar(t)[0]) < minimo or simplificar(t)[0] in GENERICAS]
