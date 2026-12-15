"""Ejecución en segundo plano. Por la cola solo pasa el identificador del documento."""

import logging
import threading
import time
import uuid
from collections import Counter
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.db.models import Q
from django.utils import timezone

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar

from . import avisos, consumo
from .errores import Cancelado, ErrorProceso
from .models import Contenido, Correspondencias, Documento, Trabajo
from .procesadores import PROCESADORES

log = logging.getLogger(__name__)
INTENTOS = 3
LATIDO = 20  # segundos entre señales de vida
SIN_VIDA = timedelta(minutes=2)
SIN_TOMAR = timedelta(minutes=10)  # en cola sin que nadie lo empiece: el mensaje pudo perderse
Estado = Documento.Estado


def encolar(pk, espera: int = 0) -> None:
    """Se puede llamar varias veces con el mismo documento: solo lo procesará una tarea."""
    Documento.objects.filter(pk=pk).update(encolado=timezone.now())
    transaction.on_commit(lambda: procesar.apply_async([str(pk)], countdown=espera))


def turno(usuario_id) -> None:
    """Envía a la cola los siguientes documentos de los lotes del usuario, sin pasar de `LOTE_EN_PARALELO`.

    Así un lote grande no deja esperando a los trabajos de los demás: cada usuario ocupa pocos puestos a la vez
    y el siguiente documento entra en la cola cuando termina uno. Los trabajos de un solo documento no esperan.
    """
    with transaction.atomic():
        # Bloquea al usuario: dos documentos que terminan a la vez no envían más de la cuenta.
        get_user_model().objects.select_for_update().filter(pk=usuario_id).exists()
        lotes = Documento.objects.filter(
            trabajo__propietario_id=usuario_id,
            trabajo__tipo=Trabajo.Tipo.LOTE,
            trabajo__estado__in=Trabajo.ACTIVOS,
        )
        ocupados = lotes.filter(
            Q(estado=Estado.EN_PROCESO) | Q(estado=Estado.EN_COLA, encolado__isnull=False)
        ).count()
        libres = settings.LOTE_EN_PARALELO - ocupados
        if libres <= 0:
            return
        siguientes = lotes.filter(estado=Estado.EN_COLA, encolado__isnull=True).order_by(
            "trabajo__creado", "orden"
        )
        for pk in siguientes.values_list("pk", flat=True)[:libres]:
            encolar(pk)


class _Latido(threading.Thread):
    """Señal de vida mientras el proceso espera, por ejemplo, la respuesta del modelo."""

    def __init__(self, vigente):
        super().__init__(daemon=True)
        self.vigente, self.fin = vigente, threading.Event()

    def run(self):
        while not self.fin.wait(LATIDO):
            try:
                self.vigente().update(latido=timezone.now())
            except DatabaseError as e:
                log.warning("no se puede anotar la señal de vida: %s", type(e).__name__)
                close_old_connections()
        connection.close()


@shared_task
def procesar(pk: str) -> None:
    ejecucion = uuid.uuid4()
    # Solo una tarea puede pasar de aquí, aunque el mensaje llegue repetido.
    tomado = Documento.objects.filter(pk=pk, estado=Estado.EN_COLA).update(
        estado=Estado.EN_PROCESO, ejecucion=ejecucion, latido=timezone.now(), progreso=0
    )
    if not tomado:
        return
    documento = Documento.objects.select_related("trabajo__propietario").get(pk=pk)
    Trabajo.objects.filter(pk=documento.trabajo_id, estado=Trabajo.Estado.EN_COLA).update(
        estado=Trabajo.Estado.EN_PROCESO, iniciado=timezone.now()
    )

    def vigente():
        return Documento.objects.filter(pk=pk, ejecucion=ejecucion, estado=Estado.EN_PROCESO)

    def avanzar(porcentaje: int) -> None:
        if not vigente().update(progreso=max(0, min(99, porcentaje)), latido=timezone.now()):
            raise Cancelado

    latido = _Latido(vigente)
    latido.start()
    empieza = time.monotonic()
    try:
        salida = PROCESADORES[documento.trabajo.tipo](documento, avanzar)
        with transaction.atomic():
            # Primero se confirma que sigue siendo suyo: si no, no se guarda nada.
            if not vigente().update(
                estado=Estado.TERMINADO,
                progreso=100,
                error="",
                resumen=salida.resumen,
                avisos=salida.avisos,
            ):
                raise Cancelado
            for tipo, datos in salida.contenidos.items():
                documento.guardar(tipo, datos)
            documento.borrar(*Contenido.TEMPORALES)
            consumo.confirmar(documento, salida.uso, time.monotonic() - empieza)
    except Cancelado:
        return
    except ErrorProceso as e:
        log.warning("falla el documento %s: %s", pk, e.codigo)
        _fallar(vigente, e.codigo, reintentable=e.reintentable)
    except Exception:
        log.exception("error inesperado en el documento %s", pk)
        _fallar(vigente, "interno", reintentable=False)
    finally:
        latido.fin.set()
        if documento.trabajo.tipo == Trabajo.Tipo.LOTE:
            turno(documento.trabajo.propietario_id)
    cerrar(documento.trabajo)


def _fallar(vigente, codigo: str, *, reintentable: bool) -> None:
    with transaction.atomic():
        d = vigente().select_for_update().first()
        if not d:
            return
        d.intentos += 1
        d.ejecucion = None
        if reintentable and d.intentos < INTENTOS:
            d.estado = Estado.EN_COLA
            encolar(d.pk, espera=30 * 2**d.intentos)
        else:
            d.estado, d.error = Estado.FALLIDO, codigo
            d.borrar(*Contenido.TEMPORALES)
            consumo.anular(d.pk)  # un documento que falla no consume cuota
        d.save(update_fields=["estado", "error", "intentos", "ejecucion"])


def cerrar(trabajo: Trabajo) -> None:
    if not trabajo.cerrar_si_procede():
        return
    documentos = list(trabajo.documentos.values_list("estado", "error", "resumen"))
    detecciones = Counter()
    for _, _, resumen in documentos:
        detecciones.update(resumen)
    bien = trabajo.estado == Trabajo.Estado.TERMINADO
    registrar(
        Operacion.TERMINAR_TRABAJO,
        Resultado.CORRECTO if bien else Resultado.ERROR,
        usuario=trabajo.propietario.username,
        trabajo=trabajo.pk,
        tipo=trabajo.tipo,
        documentos=len(documentos),
        fallidos=sum(e == Estado.FALLIDO for e, _, _ in documentos),
        errores=sorted({error for _, error, _ in documentos if error}),
        detecciones=dict(detecciones),
    )
    avisos.por_correo(trabajo)


@shared_task
def recuperar() -> None:
    """Devuelve a la cola lo que dejó a medias un worker que ya no existe. Se ejecuta cada minuto."""
    ahora = timezone.now()
    for d in Documento.objects.filter(estado=Estado.EN_PROCESO, latido__lt=ahora - SIN_VIDA):
        log.warning("se recupera el documento %s", d.pk)

        def vigente(d=d):
            return Documento.objects.filter(
                pk=d.pk, ejecucion=d.ejecucion, estado=Estado.EN_PROCESO, latido__lt=ahora - SIN_VIDA
            )

        _fallar(vigente, "interrumpido", reintentable=True)
        cerrar(d.trabajo)
    perdidos = Documento.objects.filter(
        estado=Estado.EN_COLA, trabajo__estado__in=Trabajo.ACTIVOS, encolado__lt=ahora - SIN_TOMAR
    )
    for pk in perdidos.values_list("pk", flat=True):
        encolar(pk)
    # Si se perdió el aviso de que un documento había terminado, el lote seguiría esperando.
    esperando = Documento.objects.filter(
        estado=Estado.EN_COLA, encolado__isnull=True, trabajo__estado__in=Trabajo.ACTIVOS
    )
    for usuario in set(esperando.values_list("trabajo__propietario_id", flat=True)):
        turno(usuario)


@shared_task
def caducar_correspondencias() -> None:
    """Desde que caducan ya no se pueden descargar, aunque esta tarea se retrase."""
    n, _ = Correspondencias.objects.filter(caduca__lte=timezone.now()).delete()
    if n:
        registrar(Operacion.CADUCAR_CORRESPONDENCIAS, registros=n)
