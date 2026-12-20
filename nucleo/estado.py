"""Estado de los servicios y métricas para la supervisión. Solo cifras: nunca contenido ni nombres."""

import logging
import shutil
import tempfile
import time

import redis
from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, connection
from django.db.models import Count, Min, Q, Sum
from django.utils import timezone

log = logging.getLogger(__name__)

LATIDO = "latido:tareas"  # lo actualiza `trabajos.tareas.recuperar`, que el planificador lanza cada minuto
SIN_LATIDO = 180  # segundos sin latido para dar por paradas las tareas
ESPACIO_MINIMO = 1024**3  # bytes libres en la carpeta temporal
COLAS = ("celery", "entrada")  # la del proceso de los documentos y la de la comprobación de los ficheros


def latir() -> None:
    cache.set(LATIDO, time.time(), None)


def _base_de_datos() -> bool:
    with connection.cursor() as c:
        c.execute("SELECT 1")
    return True


def _redis() -> bool:
    with redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2, socket_connect_timeout=2) as r:
        return bool(r.ping())


def _tareas() -> bool:
    """El planificador y al menos un worker funcionan: el latido lo envía uno y lo ejecuta el otro."""
    latido = cache.get(LATIDO)
    return latido is not None and time.time() - latido < SIN_LATIDO


def _espacio() -> bool:
    return shutil.disk_usage(settings.FILE_UPLOAD_TEMP_DIR or tempfile.gettempdir()).free >= ESPACIO_MINIMO


def _modelo() -> bool:
    from parametros.valores import leer

    return bool(settings.LITELLM_BASE_URL and leer("modelo").deteccion)


def _almacen() -> bool:
    from trabajos import almacen

    try:
        return almacen.requerido().responde()
    except almacen.ErrorAlmacen as e:
        log.error("comprobación almacen: %s", e)
        return False


def _antivirus() -> bool:
    from trabajos import antivirus

    return antivirus.responde()


def componentes() -> dict[str, bool]:
    """Cada servicio, correcto o no. El motivo de un fallo va al log, no a la respuesta."""
    pruebas = {"base_de_datos": _base_de_datos, "redis": _redis, "tareas": _tareas, "espacio": _espacio}
    pruebas["modelo"] = _modelo
    if settings.CLAMAV:
        pruebas["antivirus"] = _antivirus
    if settings.ALMACEN_S3_URL:
        pruebas["almacen"] = _almacen
    estado = {}
    for nombre, prueba in pruebas.items():
        try:
            estado[nombre] = bool(prueba())
        except (DatabaseError, redis.RedisError, OSError) as e:
            log.error("comprobación %s: %s", nombre, type(e).__name__)
            estado[nombre] = False
    return estado


def _linea(nombre: str, valor, **etiquetas) -> str:
    if etiquetas:
        texto = ",".join(f'{k}="{v}"' for k, v in sorted(etiquetas.items()))
        return f"{nombre}{{{texto}}} {valor}"
    return f"{nombre} {valor}"


def metricas() -> str:
    """Formato de texto de Prometheus. Los contadores son totales desde el principio, como pide Prometheus."""
    from trabajos.models import Consumo, Contenido, Documento, ObjetoPorBorrar, Trabajo

    lineas = []

    def metrica(nombre, tipo, ayuda, valores):
        lineas.extend([f"# HELP {nombre} {ayuda}", f"# TYPE {nombre} {tipo}"])
        lineas.extend(_linea(nombre, v, **e) for e, v in valores)

    estado = componentes()
    metrica(
        "anonimizador_componente_correcto",
        "gauge",
        "1 si el servicio funciona.",
        [({"componente": c}, int(v)) for c, v in estado.items()],
    )
    if not estado["base_de_datos"]:
        return "\n".join(lineas) + "\n"
    pendientes = dict(
        Documento.objects.filter(estado__in=Documento.PENDIENTES)
        .values("estado")
        .annotate(n=Count("pk"))
        .values_list("estado", "n")
    )
    metrica(
        "anonimizador_documentos_pendientes",
        "gauge",
        "Documentos en espera o en proceso.",
        [({"estado": e}, pendientes.get(e, 0)) for e in Documento.PENDIENTES],
    )
    activos = Trabajo.objects.filter(estado__in=(Trabajo.Estado.EN_COLA, Trabajo.Estado.EN_PROCESO))
    metrica(
        "anonimizador_trabajos_activos", "gauge", "Trabajos en espera o en proceso.", [({}, activos.count())]
    )
    mas_antiguo = Documento.objects.filter(estado=Documento.Estado.EN_COLA, encolado__isnull=False).aggregate(
        m=Min("encolado")
    )["m"]
    espera = (timezone.now() - mas_antiguo).total_seconds() if mas_antiguo else 0
    metrica(
        "anonimizador_espera_maxima_segundos",
        "gauge",
        "Lo que lleva en la cola el documento que más espera.",
        [({}, round(espera, 1))],
    )
    hechos = Consumo.objects.filter(estado=Consumo.Estado.CONSUMIDO).aggregate(
        documentos=Count("pk"),
        paginas=Sum("paginas"),
        segundos=Sum("segundos"),
        entrada=Sum("tokens_entrada"),
        salida=Sum("tokens_salida"),
    )
    metrica(
        "anonimizador_documentos_terminados_total",
        "counter",
        "Documentos terminados correctamente.",
        [({}, hechos["documentos"])],
    )
    metrica("anonimizador_paginas_total", "counter", "Páginas procesadas.", [({}, hechos["paginas"] or 0)])
    metrica(
        "anonimizador_proceso_segundos_total",
        "counter",
        "Tiempo de proceso de los documentos terminados.",
        [({}, round(hechos["segundos"] or 0, 1))],
    )
    metrica(
        "anonimizador_tokens_modelo_total",
        "counter",
        "Tokens del modelo de lenguaje.",
        [({"tipo": "entrada"}, hechos["entrada"] or 0), ({"tipo": "salida"}, hechos["salida"] or 0)],
    )
    fallidos = (
        Consumo.objects.filter(estado=Consumo.Estado.ANULADO)
        .exclude(error="")
        .values("error")
        .annotate(n=Count("pk"))
        .order_by("error")
    )
    metrica(
        "anonimizador_documentos_fallidos_total",
        "counter",
        "Documentos fallidos, por código de error.",
        [({"error": f["error"]}, f["n"]) for f in fallidos],
    )
    guardado = Contenido.objects.aggregate(
        bd=Sum("tamano", filter=Q(clave__isnull=True), default=0),
        almacen=Sum("tamano", filter=Q(clave__isnull=False), default=0),
    )
    metrica(
        "anonimizador_contenido_bytes",
        "gauge",
        "Tamaño cifrado del contenido de los documentos, en la base de datos o en el almacén de objetos.",
        [({"sitio": sitio}, n) for sitio, n in guardado.items()],
    )
    metrica(
        "anonimizador_almacen_por_borrar",
        "gauge",
        "Objetos del almacén cuyo contenido se ha borrado y que aún no se han borrado de él.",
        [({}, ObjetoPorBorrar.objects.count())],
    )
    lineas.extend(_comunes())
    return "\n".join(lineas) + "\n"


def _cabecera(nombre: str, tipo: str, ayuda: str) -> list[str]:
    return [f"# HELP {nombre} {ayuda}", f"# TYPE {nombre} {tipo}"]


def _pares(grupo: dict[str, float]) -> dict[str, tuple[float, int]]:
    """De los contadores «nombre:segundos» y «nombre:n», el par (suma, número) de cada nombre."""
    return {
        clave.removesuffix(":segundos"): (valor, int(grupo.get(clave.removesuffix(":segundos") + ":n", 0)))
        for clave, valor in grupo.items()
        if clave.endswith(":segundos")
    }


def _resumen(nombre: str, ayuda: str, pares: dict[str, tuple[float, int]], **etiquetas) -> list[str]:
    """Resumen de Prometheus (suma y número). `etiquetas` da, para cada clave de `pares`, sus etiquetas."""
    lineas = _cabecera(nombre, "summary", ayuda)
    for clave, (suma, n) in sorted(pares.items()):
        e = {k: f(clave) for k, f in etiquetas.items()}
        lineas += [_linea(f"{nombre}_sum", round(suma, 3), **e), _linea(f"{nombre}_count", n, **e)]
    return lineas


def _comunes() -> list[str]:
    """Las métricas que suman todos los procesos en Redis (ver `nucleo.contadores`) y las colas de Celery."""
    from . import contadores, semaforo

    lineas = []
    try:
        with contadores.conexion().pipeline(transaction=False) as p:
            for cola in COLAS:
                p.llen(cola)
            longitudes = p.execute()
        lineas += _cabecera(
            "anonimizador_cola_mensajes", "gauge", "Mensajes esperando en cada cola de Celery."
        )
        lineas += [
            _linea("anonimizador_cola_mensajes", n, cola=c) for c, n in zip(COLAS, longitudes, strict=True)
        ]
    except redis.RedisError as e:
        log.warning("no se puede leer la longitud de las colas: %s", type(e).__name__)
    lineas += _cabecera(
        "anonimizador_modelo_peticiones_en_curso", "gauge", "Peticiones a LiteLLM en curso, si se limitan."
    )
    lineas.append(_linea("anonimizador_modelo_peticiones_en_curso", semaforo.ocupados("litellm")))
    modelo = _pares(contadores.leer("modelo"))
    turno = modelo.pop("turno", None)
    lineas += _cabecera(
        "anonimizador_modelo_peticiones_total",
        "counter",
        "Peticiones a LiteLLM por uso (deteccion, vision) y resultado (correcta, limitada, error_servidor, "
        "rechazada, sin_conexion).",
    )
    for clave, (_, n) in sorted(modelo.items()):
        uso, _, resultado = clave.partition(":")
        lineas.append(_linea("anonimizador_modelo_peticiones_total", n, uso=uso, resultado=resultado))
    lineas += _resumen(
        "anonimizador_modelo_peticion_segundos",
        "Duración de las peticiones a LiteLLM, por uso y resultado.",
        modelo,
        uso=lambda c: c.partition(":")[0],
        resultado=lambda c: c.partition(":")[2],
    )
    lineas += _resumen(
        "anonimizador_modelo_turno_segundos",
        "Espera hasta que queda libre una petición a LiteLLM, si se limitan las simultáneas.",
        {"turno": turno} if turno else {},
    )
    lineas += _resumen(
        "anonimizador_cola_espera_segundos",
        "Espera en la cola hasta que empieza el proceso de cada documento.",
        _pares(contadores.leer("cola")),
    )
    lineas += _resumen(
        "anonimizador_fase_segundos",
        "Duración de cada fase del proceso de los documentos («total»: el documento entero).",
        _pares(contadores.leer("fases")),
        fase=lambda c: c,
    )
    validacion = contadores.leer("validacion")
    lineas += _resumen(
        "anonimizador_validacion_segundos",
        "Duración de la comprobación de cada fichero subido (antivirus y análisis aislado).",
        {k: v for k, v in _pares(validacion).items() if k == "validar"},
    )
    lineas += _cabecera(
        "anonimizador_ficheros_rechazados_total",
        "counter",
        "Ficheros rechazados al comprobarlos, por motivo.",
    )
    lineas += [
        _linea("anonimizador_ficheros_rechazados_total", int(n), motivo=c.removeprefix("rechazo:"))
        for c, n in sorted(validacion.items())
        if c.startswith("rechazo:")
    ]
    return lineas
