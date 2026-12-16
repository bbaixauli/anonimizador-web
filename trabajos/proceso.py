"""Detección y transformación con la configuración fijada en el trabajo."""

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from motor import reglas, verificacion
from motor.analisis import Excepcion, Hallazgo, analizar
from motor.infotipos import INFOTIPOS
from motor.llm import Uso
from motor.propios import ErrorPatron, PatronCostoso, Propio
from motor.sustitucion import Modo, Procedimiento, Sustituidor, Transformado

from . import consumo, modelo, restantes, tiempos
from .correspondencias import entidades
from .errores import ErrorProceso
from .models import Contenido, Documento, Trabajo
from .procesadores import Salida
from .revision import pendiente, pide_revision, revisado

log = logging.getLogger(__name__)


def _por_reglas(texto: str, trabajo: Trabajo, privado: dict) -> list:
    infotipos = privado["infotipos"]
    predefinidos = [c for c in infotipos if c in INFOTIPOS]
    por_reglas = reglas.detectar(texto, trabajo.configuracion["proceso"]["umbral"] / 100, predefinidos)
    for codigo, i in infotipos.items():
        if codigo not in INFOTIPOS and (i["patrones"] or i["terminos"]):
            propio = Propio(codigo, tuple(i["patrones"]), tuple(i["terminos"]), tuple(i["contexto"]))
            try:
                por_reglas += propio.detectar(texto)
            except PatronCostoso:
                raise ErrorProceso("patron_costoso") from None
            except ErrorPatron:
                raise ErrorProceso("patron_no_valido") from None
    return por_reglas


def _excepciones(privado: dict) -> list[Excepcion]:
    return [
        Excepcion(**(e | {"infotipos": frozenset(e["infotipos"]) if e.get("infotipos") else None}))
        for e in privado["excepciones"]
    ]


def reglas_del_trabajo(trabajo: Trabajo, descartados=()) -> Callable[[str], list[tuple[int, int, str]]]:
    """Las reglas de detección del trabajo, sin las excepciones ni lo descartado al revisar, para verificar el
    resultado."""
    privado = trabajo.abrir_privado()
    excepciones = _excepciones(privado) + [Excepcion(termino=v) for v in descartados]

    def detectar_(texto: str) -> list[tuple[int, int, str]]:
        return [
            (d.inicio, d.fin, d.infotipo)
            for d in _por_reglas(texto, trabajo, privado)
            if not any(e.afecta(d.infotipo, texto[d.inicio : d.fin]) for e in excepciones)
        ]

    return detectar_


def detectar(
    texto: str, trabajo: Trabajo, avanzar: Callable[[float], None]
) -> tuple[list[Hallazgo], list[str], Uso]:
    """Datos que hay que ocultar, avisos y uso del modelo. `avanzar` recibe la parte completada, de 0 a 1."""
    privado, configuracion = trabajo.abrir_privado(), trabajo.configuracion
    infotipos = privado["infotipos"]
    with tiempos.fase("reglas"):
        por_reglas = _por_reglas(texto, trabajo, privado)
    descripciones = {c: i["descripcion"] for c, i in infotipos.items() if i["descripcion"]}
    por_modelo, uso = [], Uso()
    if descripciones:  # basta con las reglas si solo se buscan infotipos propios con formato o términos
        with tiempos.fase("modelo"):
            por_modelo, uso = modelo.detectar(texto, configuracion, descripciones, avanzar)
    excepciones = _excepciones(privado)
    avisos = ["entidad_no_localizada"] if uso.no_localizadas else []
    return analizar(texto, por_reglas, por_modelo, excepciones=excepciones), avisos, uso


def transformar(
    texto: str, hallazgos: list[Hallazgo], trabajo: Trabajo, documento: Documento | None = None
) -> Transformado:
    """Sustituye los datos. En un lote, el mismo dato tiene el mismo seudónimo en todos los documentos, salvo
    que se haya pedido lo contrario: entonces cada documento tiene los suyos y no se pueden relacionar."""
    c = trabajo.configuracion
    if documento is not None and not c.get("coherente", True):
        hallazgos = [replace(h, entidad=f"{documento.orden}:{h.entidad}") for h in hallazgos]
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


def verificar_texto(
    original: str, hallazgos: list[Hallazgo], r: Transformado, trabajo: Trabajo, descartados=()
) -> None:
    """El texto resultante no contiene ningún dato detectado. Los sustitutos se borran antes de buscar."""
    texto = list(r.texto)
    for a, b, _infotipo in r.tramos:
        texto[a:b] = " " * (b - a)
    valores = [
        v for v in dict.fromkeys(original[h.inicio : h.fin] for h in hallazgos) if v not in descartados
    ]
    fugas = verificacion.comprobar(
        [("texto", "".join(texto))], valores, detectar=reglas_del_trabajo(trabajo, descartados), datos=True
    )
    tipos = {original[h.inicio : h.fin]: h.infotipo for h in hallazgos}
    restantes.anotar(fugas, valores, tipos, trabajo)


def procesar_texto(documento: Documento, avanzar: Callable[[int], None]) -> Salida:
    texto = documento.abrir(Contenido.Tipo.ORIGINAL).decode()
    if r := revisado(documento):
        hallazgos, avisos, uso, descartados = r.hallazgos, r.avisos, r.uso, r.descartados
    else:
        hallazgos, avisos, modelo_ = detectar(
            texto, documento.trabajo, lambda parte: avanzar(int(95 * parte))
        )
        uso, descartados = consumo.de_uso(modelo_), []
        if pide_revision(documento):
            return pendiente(documento, texto=texto, hallazgos=hallazgos, avisos=avisos, uso=uso)
    t = transformar(texto, hallazgos, documento.trabajo)
    verificar_texto(texto, hallazgos, t, documento.trabajo, descartados)
    return Salida(
        {Contenido.Tipo.RESULTADO: {"texto": t.texto, "tramos": t.tramos}},
        dict(Counter(h.infotipo for h in hallazgos)),
        avisos,
        {"caracteres": len(texto)} | uso,
    )
