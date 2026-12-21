"""Ejecución en segundo plano. Por la cola solo pasa el identificador del documento."""

import logging
import tempfile
import threading
import time
import uuid
from collections import Counter
from datetime import timedelta
from pathlib import Path

from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.db.models import Q
from django.utils import timezone

from auditoria.models import Operacion, Resultado
from auditoria.registro import registrar
from nucleo import contadores
from nucleo import estado as supervision
from parametros.valores import leer

from . import almacen, avisos, consumo, restantes, subida, tiempos
from .errores import Cancelado, ErrorProceso
from .models import Consumo, Contenido, Correspondencias, Documento, ObjetoPorBorrar, Trabajo
from .procesadores import PROCESADORES

log = logging.getLogger(__name__)
RETRASO_PAPELERA = timedelta(hours=1)
INTENTOS = 3
LATIDO = 20  # segundos entre señales de vida
SIN_VIDA = timedelta(minutes=2)
SIN_TOMAR = timedelta(minutes=10)  # en cola sin que nadie lo empiece: el mensaje pudo perderse
Estado = Documento.Estado


def encolar(pk, espera: int = 0) -> None:
    """Se puede llamar varias veces con el mismo documento: solo lo procesará una tarea."""
    Documento.objects.filter(pk=pk).update(encolado=timezone.now())
    transaction.on_commit(lambda: procesar.apply_async([str(pk)], countdown=espera))


def validar_despues(pk) -> None:
    """Pide comprobar el fichero de un documento recién subido, en la cola `entrada` (ver `validar`)."""
    Documento.objects.filter(pk=pk).update(encolado=timezone.now())
    transaction.on_commit(lambda: validar.apply_async([str(pk)]))


@shared_task
def validar(pk: str) -> None:
    """Antivirus y análisis aislado del fichero de un documento. Si se admite, queda listo para procesarse; si
    no, rechazado con su motivo y sin el contenido. Al comprobar el último de un trabajo ya enviado, lo pone en
    la cola o lo rechaza (`Trabajo.completar_envio`)."""
    ejecucion, ahora = uuid.uuid4(), timezone.now()
    # Solo una tarea puede pasar de aquí, aunque el mensaje llegue repetido; otra, si la anterior se perdió.
    tomado = (
        Documento.objects.filter(pk=pk, estado=Estado.VALIDANDO)
        .filter(Q(latido__isnull=True) | Q(latido__lt=ahora - SIN_TOMAR))
        .update(ejecucion=ejecucion, latido=ahora)
    )
    if not tomado:
        return
    documento = Documento.objects.select_related("trabajo__propietario").get(pk=pk)
    empieza, rechazo, paginas = time.monotonic(), None, 0
    try:
        datos = documento.abrir(Contenido.Tipo.ORIGINAL)
        if datos is None:
            raise almacen.ContenidoPerdido
        paginas = subida.comprobar(datos, documento.formato)
    except subida.Rechazo as r:
        rechazo = r
    except almacen.ErrorAlmacen as e:
        # Se queda tomado: `recuperar` lo vuelve a pedir cuando pase SIN_TOMAR.
        log.warning("no se puede leer el documento %s del almacén: %s", pk, e)
        return
    except almacen.ContenidoPerdido:
        log.warning("falta el original del documento %s", pk)
        rechazo = subida.Rechazo("interno")
    except Exception:
        log.exception("error inesperado al comprobar el documento %s", pk)
        rechazo = subida.Rechazo("interno")
    finally:
        contadores.medir("validacion", "validar", time.monotonic() - empieza)
    with transaction.atomic():
        # Primero el trabajo, como en `Trabajo.enviar`: así no se cruzan.
        trabajo = Trabajo.objects.select_for_update().filter(pk=documento.trabajo_id).first()
        vigente = Documento.objects.filter(pk=pk, ejecucion=ejecucion, estado=Estado.VALIDANDO)
        if trabajo is None:
            return
        if rechazo:
            if not vigente.update(
                estado=Estado.RECHAZADO, error=rechazo.codigo, detalle_error=rechazo.cifras, ejecucion=None
            ):
                return
            documento.borrar(Contenido.Tipo.ORIGINAL)
            contadores.contar("validacion", f"rechazo:{rechazo.codigo}")
            subida.auditar(rechazo, usuario=trabajo.propietario.username, trabajo=trabajo.pk)
        elif not vigente.update(
            estado=Estado.EN_COLA, paginas=paginas, ejecucion=None, encolado=None, latido=None
        ):
            return
        if trabajo.estado == Trabajo.Estado.VALIDANDO and not trabajo.documentos.filter(
            estado=Estado.VALIDANDO
        ):
            trabajo.completar_envio()


def turno(usuario_id) -> None:
    """Envía a la cola los siguientes documentos de los lotes del usuario, sin pasar de «Configuración → Proceso».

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
        libres = int(leer("proceso").lote) - ocupados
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
    if documento.encolado:
        contadores.medir("cola", "espera", max(0.0, (timezone.now() - documento.encolado).total_seconds()))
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
    fases, quedan = tiempos.empezar(), restantes.empezar()
    try:
        salida = PROCESADORES[documento.trabajo.tipo](documento, avanzar)
        if quedan and not salida.pendiente:
            salida.avisos.append("datos_restantes")
            salida.contenidos[Contenido.Tipo.RESTANTES] = restantes.lista(quedan)
        with transaction.atomic():
            # Primero se confirma que sigue siendo suyo: si no, no se guarda nada.
            if not vigente().update(
                estado=Estado.REVISION if salida.pendiente else Estado.TERMINADO,
                progreso=100,
                error="",
                resumen=salida.resumen,
                avisos=salida.avisos,
            ):
                raise Cancelado
            for tipo, datos in salida.contenidos.items():
                documento.guardar(tipo, datos)
            # Pendiente de revisión, se conserva el original hasta que se revise o caduque la revisión.
            if not salida.pendiente:
                documento.borrar(*Contenido.TEMPORALES)
                consumo.confirmar(documento, salida.uso, time.monotonic() - empieza, salida.resumen)
    except Cancelado:
        return
    except ErrorProceso as e:
        log.warning("falla el documento %s: %s", pk, e.codigo)
        _fallar(vigente, e.codigo, reintentable=e.reintentable)
    except almacen.ErrorAlmacen as e:
        log.warning("falla el documento %s: el almacén no responde: %s", pk, e)
        _fallar(vigente, "almacen_no_disponible", reintentable=True)
    except almacen.ContenidoPerdido:
        log.warning("falla el documento %s: falta su contenido en el almacén", pk)
        _fallar(vigente, "contenido_perdido", reintentable=False)
    except Exception:
        log.exception("error inesperado en el documento %s", pk)
        _fallar(vigente, "interno", reintentable=False)
    finally:
        latido.fin.set()
        total = time.monotonic() - empieza
        log.info("tiempos del documento %s: %s", pk, tiempos.resumen(fases, total))
        tiempos.publicar(fases, total)
        restantes.terminar()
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
            consumo.anular(d.pk, error=codigo)  # un documento que falla no consume cuota
        d.save(update_fields=["estado", "error", "intentos", "ejecucion"])


def cerrar(trabajo: Trabajo) -> None:
    if not trabajo.cerrar_si_procede():
        return
    if trabajo.estado == Trabajo.Estado.REVISION:
        avisos.por_correo(trabajo)  # la auditoría lo registra al terminar, tras la revisión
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
    supervision.latir()  # demuestra que el planificador y algún worker funcionan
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
    # Ficheros por comprobar cuyo mensaje se perdió o cuya comprobación se cortó.
    sin_comprobar = Documento.objects.filter(estado=Estado.VALIDANDO, encolado__lt=ahora - SIN_TOMAR).filter(
        Q(latido__isnull=True) | Q(latido__lt=ahora - SIN_TOMAR)
    )
    for pk in sin_comprobar.values_list("pk", flat=True):
        validar_despues(pk)
    # Trabajos enviados con todos sus ficheros comprobados que no llegaron a seguir, por ejemplo tras un corte.
    for t in Trabajo.objects.filter(estado=Trabajo.Estado.VALIDANDO).exclude(
        documentos__estado=Estado.VALIDANDO
    ):
        with transaction.atomic():
            bloqueado = (
                Trabajo.objects.select_for_update().filter(pk=t.pk, estado=Trabajo.Estado.VALIDANDO).first()
            )
            if bloqueado and not bloqueado.documentos.filter(estado=Estado.VALIDANDO).exists():
                bloqueado.completar_envio()


@shared_task
def caducar_correspondencias() -> None:
    """Desde que caducan ya no se pueden descargar, aunque esta tarea se retrase."""
    n, _ = Correspondencias.objects.filter(caduca__lte=timezone.now()).delete()
    if n:
        registrar(Operacion.CADUCAR_CORRESPONDENCIAS, registros=n)


@shared_task
def caducar_trabajos() -> None:
    """Borra los resultados y los borradores caducados. Un fallo deja un error en el log, que debe vigilarse."""
    ahora, hechos, fallos = timezone.now(), Counter(), 0
    caducados = Trabajo.objects.filter(caduca__lte=ahora).exclude(estado__in=Trabajo.ACTIVOS)
    # Los que quedaron sin contenido, cuando ya no tienen tabla de correspondencias vigente.
    vacios = Trabajo.objects.filter(estado=Trabajo.Estado.CADUCADO).exclude(
        correspondencias__caduca__gt=ahora
    )
    for t in [*caducados, *vacios]:
        try:
            hechos[t.caducar()] += 1
        except Exception:
            fallos += 1
            log.exception("ALERTA: no se puede borrar el trabajo caducado %s", t.pk)
    if hechos:
        registrar(Operacion.CADUCAR_TRABAJOS, registros=sum(hechos.values()))
    if fallos:
        registrar(Operacion.CADUCAR_TRABAJOS, Resultado.ERROR, registros=fallos, motivo="borrado_fallido")


@shared_task
def vaciar_papelera() -> None:
    """Borra del almacén los objetos de los contenidos borrados o sustituidos. Si no se puede, se reintenta en
    la siguiente ejecución, y se avisa si alguno lleva pendiente más de una hora."""
    if not ObjetoPorBorrar.objects.exists():
        return
    _, pendientes = almacen.vaciar_papelera()
    if pendientes:
        retraso = (
            timezone.now() - ObjetoPorBorrar.objects.order_by("fecha").values_list("fecha", flat=True)[0]
        )
        if retraso > RETRASO_PAPELERA:
            log.error("ALERTA: %d objetos del almacén llevan más de una hora sin poder borrarse", pendientes)


def _ficheros_abandonados(carpeta: Path, antiguedad: timedelta) -> list[Path]:
    """Ficheros temporales de subidas que Django no llegó a borrar, por ejemplo si se cortó el proceso."""
    limite = time.time() - antiguedad.total_seconds()
    return [f for f in carpeta.glob("*.upload*") if f.is_file() and f.stat().st_mtime < limite]


@shared_task
def limpiar_temporales() -> None:
    """Borra lo que debería haberse borrado ya: contenidos temporales de documentos acabados, reservas de
    consumo de documentos que ya no existen, ficheros de subidas abandonados y objetos del almacén sin contenido
    que los use."""
    temporales = (
        Contenido.objects.filter(tipo__in=Contenido.TEMPORALES)
        .exclude(documento__estado__in=Documento.PENDIENTES)
        .exclude(documento__trabajo__estado=Trabajo.Estado.BORRADOR)
    )
    contenidos, _ = temporales.delete()
    reservas = (
        Consumo.objects.filter(estado=Consumo.Estado.RESERVADO, fecha__lt=timezone.now() - timedelta(days=1))
        .exclude(documento__in=Documento.objects.values("pk"))
        .update(estado=Consumo.Estado.ANULADO)
    )
    ficheros, fallos = 0, 0
    try:
        huerfanos = almacen.borrar_huerfanos()
    except almacen.ErrorAlmacen as e:
        huerfanos = 0
        fallos += 1
        log.error("ALERTA: no se pueden revisar los objetos huérfanos del almacén: %s", e)
    carpeta = Path(settings.FILE_UPLOAD_TEMP_DIR or tempfile.gettempdir())
    for f in _ficheros_abandonados(carpeta, timedelta(hours=1)):
        try:
            f.unlink()
            ficheros += 1
        except OSError as e:
            fallos += 1
            log.error("ALERTA: no se puede borrar un fichero temporal: %s", type(e).__name__)
    if contenidos or reservas or ficheros or huerfanos:
        registrar(Operacion.LIMPIAR_TEMPORALES, registros=contenidos + reservas + ficheros + huerfanos)
    if fallos:
        registrar(Operacion.LIMPIAR_TEMPORALES, Resultado.ERROR, registros=fallos, motivo="borrado_fallido")
