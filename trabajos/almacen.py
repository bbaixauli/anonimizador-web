"""Dónde se guarda el contenido cifrado de los documentos: en PostgreSQL (por defecto) o en un almacenamiento de
objetos compatible con S3, como RustFS, si se configuran las variables `ALMACEN_S3_*`.

Al almacén solo llega contenido ya cifrado por la aplicación (`nucleo.cifrado`), con una clave aleatoria que no
dice nada del documento. La base de datos sigue siendo el índice: `Contenido.clave` indica dónde está cada uno.

Borrado: un trigger de PostgreSQL apunta en `ObjetoPorBorrar`, en la misma transacción, la clave de cada
contenido que se borra o se sustituye, por cualquier camino (también en cascada). La tarea `vaciar_papelera`
borra después esos objetos. Si una transacción se deshace, no queda nada apuntado y el objeto sigue siendo
válido. Los objetos que se subieron pero cuya fila no llegó a guardarse los borra `borrar_huerfanos`, y la regla
de ciclo de vida del bucket (ver `preparar`) borra todo lo que supere la retención máxima.
"""

import logging
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from functools import cache

import boto3
import botocore.exceptions
from botocore.config import Config
from django.conf import settings
from django.shortcuts import render
from django.utils import timezone

from motor import red

log = logging.getLogger(__name__)
PREFIJO = "contenido/"
CADUCIDAD_DIAS = 32  # más que la retención máxima configurable de un resultado (720 horas)
LOTE = 1000  # objetos por petición de borrado, el máximo de S3


class ErrorAlmacen(Exception):
    """El almacén no responde o rechaza la operación: se puede reintentar más tarde."""


class ContenidoPerdido(Exception):
    """La base de datos apunta a un objeto que ya no existe, por ejemplo tras restaurar una copia de la base de
    datos más antigua que el almacén. No se arregla reintentando."""


class S3:
    def __init__(self, url: str, bucket: str, clave: str, secreto: str, region: str, autoridad: str = ""):
        self.bucket = bucket
        self.cliente = boto3.client(
            "s3",
            endpoint_url=url,
            aws_access_key_id=clave,
            aws_secret_access_key=secreto,
            region_name=region,
            verify=red.fichero_autoridades(autoridad) if url.startswith("https://") else False,
            config=Config(
                s3={
                    "addressing_style": "path"
                },  # el habitual en RustFS, MinIO o Ceph dentro de la organización
                # Solo las sumas de comprobación que exige la operación: no todos los servidores admiten las nuevas.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
                proxies={},  # el almacén es interno: nunca por el proxy de salida
            ),
        )

    def _llamar(self, operacion: str, **argumentos):
        try:
            return getattr(self.cliente, operacion)(Bucket=self.bucket, **argumentos)
        except botocore.exceptions.ClientError as e:
            codigo = e.response.get("Error", {}).get("Code", "")
            if codigo == "NoSuchKey" or (codigo == "404" and operacion == "get_object"):
                raise ContenidoPerdido(operacion) from None
            raise ErrorAlmacen(f"{operacion}: {codigo or type(e).__name__}") from None
        except (botocore.exceptions.BotoCoreError, OSError) as e:
            raise ErrorAlmacen(f"{operacion}: {type(e).__name__}") from None

    def subir(self, datos: bytes) -> str:
        """Guarda los datos con una clave nueva y la devuelve."""
        clave = PREFIJO + uuid.uuid4().hex
        self._llamar("put_object", Key=clave, Body=datos, ContentType="application/octet-stream")
        return clave

    def leer(self, clave: str) -> bytes:
        respuesta = self._llamar("get_object", Key=clave)
        try:
            return respuesta["Body"].read()
        except (botocore.exceptions.BotoCoreError, OSError) as e:
            raise ErrorAlmacen(f"get_object: {type(e).__name__}") from None

    def borrar(self, claves: list[str]) -> None:
        """Borra los objetos. Que alguno ya no exista no es un error."""
        for i in range(0, len(claves), LOTE):
            objetos = [{"Key": c} for c in claves[i : i + LOTE]]
            respuesta = self._llamar("delete_objects", Delete={"Objects": objetos, "Quiet": True})
            if errores := respuesta.get("Errors"):
                raise ErrorAlmacen(
                    f"delete_objects: {len(errores)} sin borrar ({errores[0].get('Code', '')})"
                )

    def antiguos(self, antes: datetime) -> Iterator[str]:
        """Claves de los objetos guardados antes de `antes`."""
        pagina = {}
        while True:
            r = self._llamar("list_objects_v2", Prefix=PREFIJO, MaxKeys=LOTE, **pagina)
            for o in r.get("Contents", []):
                if o["LastModified"] < antes:
                    yield o["Key"]
            if not r.get("IsTruncated"):
                return
            pagina = {"ContinuationToken": r["NextContinuationToken"]}

    def responde(self) -> bool:
        self._llamar("head_bucket")
        return True

    def problemas(self) -> list[str]:
        """Lo que impide borrar de verdad o guardar: códigos, sin direcciones ni claves."""
        self._llamar("head_bucket")
        problemas = []
        if self._llamar("get_bucket_versioning").get("Status") in ("Enabled", "Suspended"):
            problemas.append("versionado")  # lo borrado quedaría como versión anterior
        try:
            self._llamar("get_object_lock_configuration")
            problemas.append("bloqueo_de_objetos")  # impediría borrar antes de tiempo
        except ErrorAlmacen as e:
            if "ObjectLockConfigurationNotFound" not in str(e):
                raise
        return problemas

    def preparar(self) -> None:
        """Crea el bucket si no existe y le pone la regla que borra todo lo que supere la retención máxima."""
        try:
            self._llamar("head_bucket")
        except ErrorAlmacen:
            self._llamar("create_bucket")
        regla = {
            "ID": "anonimizador-caducidad",
            "Status": "Enabled",
            "Filter": {"Prefix": PREFIJO},
            "Expiration": {"Days": CADUCIDAD_DIAS},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
        }
        self._llamar("put_bucket_lifecycle_configuration", LifecycleConfiguration={"Rules": [regla]})


@cache
def _s3(url, bucket, clave, secreto, region, autoridad) -> S3:
    return S3(url, bucket, clave, secreto, region, autoridad)


def s3() -> S3 | None:
    """El almacén configurado, o `None` si el contenido se guarda en PostgreSQL."""
    if not settings.ALMACEN_S3_URL:
        return None
    return _s3(
        settings.ALMACEN_S3_URL,
        settings.ALMACEN_S3_BUCKET,
        settings.ALMACEN_S3_CLAVE,
        settings.ALMACEN_S3_SECRETO,
        settings.ALMACEN_S3_REGION,
        settings.CERTIFICADO_CA,
    )


def requerido() -> S3:
    """Para leer o borrar un contenido que está en el almacén: falla si ya no está configurado."""
    almacen = s3()
    if almacen is None:
        raise ErrorAlmacen("hay contenido en el almacén de objetos, pero ALMACEN_S3_URL está vacía")
    return almacen


def vaciar_papelera(lote: int = LOTE) -> tuple[int, int]:
    """Borra los objetos apuntados en `ObjetoPorBorrar`. Devuelve los borrados y los que siguen pendientes
    tras un fallo. Se puede ejecutar a la vez en varios procesos: cada fila la toma uno solo."""
    from django.db import transaction

    from .models import ObjetoPorBorrar

    borrados = 0
    while True:
        with transaction.atomic():
            filas = list(
                ObjetoPorBorrar.objects.select_for_update(skip_locked=True)
                .order_by("fecha")
                .values_list("clave", flat=True)[:lote]
            )
            if not filas:
                return borrados, 0
            try:
                requerido().borrar(filas)
            except ErrorAlmacen as e:
                log.warning("no se pueden borrar objetos del almacén: %s", e)
                return borrados, ObjetoPorBorrar.objects.count()
            ObjetoPorBorrar.objects.filter(clave__in=filas).delete()
            borrados += len(filas)


def borrar_huerfanos(antiguedad: timedelta = timedelta(hours=1)) -> int:
    """Borra los objetos sin fila en `Contenido`: subidos en una transacción que se deshizo o que falló antes
    de guardar la fila. Solo los de más de `antiguedad`, para no tocar los de una transacción en curso."""
    from .models import Contenido

    almacen = s3()
    if almacen is None:
        return 0
    huerfanos, claves = [], []

    def revisar():
        conocidas = set(Contenido.objects.filter(clave__in=claves).values_list("clave", flat=True))
        huerfanos.extend(c for c in claves if c not in conocidas)
        claves.clear()

    for clave in almacen.antiguos(timezone.now() - antiguedad):
        claves.append(clave)
        if len(claves) >= LOTE:
            revisar()
    revisar()
    if huerfanos:
        almacen.borrar(huerfanos)
    return len(huerfanos)


class Fallos:
    """Middleware: si el almacén no responde, 503 con un mensaje que invita a reintentar, en vez de un error
    inesperado; si falta un objeto, como si el contenido hubiera caducado."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, ErrorAlmacen):
            log.error("ALERTA: el almacén no responde: %s", exception)
            estado, codigo = 503, "almacen_no_disponible"
        elif isinstance(exception, ContenidoPerdido):
            log.warning("falta en el almacén un objeto al que apunta la base de datos")
            estado, codigo = 404, "contenido_perdido"
        else:
            return None
        if request.path.startswith("/api/v1/"):
            from api.v1 import error

            respuesta = error(estado, codigo)
        else:
            respuesta = render(request, f"{estado}.html", status=estado)
        if estado == 503:
            respuesta["Retry-After"] = "60"
        return respuesta
