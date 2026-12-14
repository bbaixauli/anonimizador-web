"""Detección y transformación con la configuración fijada en el trabajo."""

from collections import Counter
from collections.abc import Callable

from motor import reglas
from motor.analisis import Excepcion, Hallazgo, analizar
from motor.sustitucion import Modo, Procedimiento, Sustituidor, Transformado

from . import modelo
from .correspondencias import entidades
from .models import Contenido, Documento, Trabajo
from .procesadores import Salida


def detectar(
    texto: str, trabajo: Trabajo, avanzar: Callable[[float], None]
) -> tuple[list[Hallazgo], list[str]]:
    """Datos que hay que ocultar y avisos. `avanzar` recibe la parte completada, de 0 a 1."""
    privado, configuracion = trabajo.abrir_privado(), trabajo.configuracion
    infotipos = privado["infotipos"]
    por_reglas = reglas.detectar(texto, configuracion["proceso"]["umbral"] / 100, infotipos.keys())
    por_modelo, uso = modelo.detectar(
        texto, configuracion, {c: i["descripcion"] for c, i in infotipos.items()}, avanzar
    )
    excepciones = [Excepcion(**e) for e in privado["excepciones"]]
    avisos = ["entidad_no_localizada"] if uso.no_localizadas else []
    return analizar(texto, por_reglas, por_modelo, excepciones=excepciones), avisos


def transformar(texto: str, hallazgos: list[Hallazgo], trabajo: Trabajo) -> Transformado:
    c = trabajo.configuracion
    procedimiento, modo = Procedimiento(c["procedimiento"]), Modo(c["modo"])
    opciones = {
        "mascara": c["mascara"],
        "etiquetas": {k: i["etiqueta"] for k, i in trabajo.abrir_privado()["infotipos"].items()},
    }
    if procedimiento == Procedimiento.ANONIMIZAR:
        return Sustituidor(procedimiento, modo, **opciones).transformar(texto, hallazgos)
    with entidades(trabajo) as asignadas:
        s = Sustituidor(procedimiento, modo, entidades=asignadas, **opciones)
        return s.transformar(texto, hallazgos)


def procesar_texto(documento: Documento, avanzar: Callable[[int], None]) -> Salida:
    texto = documento.abrir(Contenido.Tipo.ORIGINAL).decode()
    hallazgos, avisos = detectar(texto, documento.trabajo, lambda parte: avanzar(int(95 * parte)))
    r = transformar(texto, hallazgos, documento.trabajo)
    return Salida(
        {Contenido.Tipo.RESULTADO: {"texto": r.texto, "tramos": r.tramos}},
        dict(Counter(h.infotipo for h in hallazgos)),
        avisos,
    )
