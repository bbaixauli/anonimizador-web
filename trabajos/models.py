import json
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.db.models.functions import Now
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from nucleo.cifrado import cifrar, descifrar
from parametros.valores import leer

from . import almacen
from .errores import AVISOS, MENSAJES, MOTIVOS_TRABAJO, mensaje_rechazo


class Trabajos(models.QuerySet):
    def de(self, usuario):
        """Toda consulta hecha desde una vista debe pasar por aquí: nadie ve trabajos ajenos."""
        return self.filter(propietario=usuario)


class Trabajo(models.Model):
    class Tipo(models.TextChoices):
        TEXTO = "texto", _("Texto")
        DOCUMENTO = "documento", _("Documento")
        LOTE = "lote", _("Lote")

    class Estado(models.TextChoices):
        BORRADOR = "borrador", _("Sin enviar")
        VALIDANDO = "validando", _("Comprobando los ficheros")  # enviado: entra en la cola al comprobarlos
        EN_COLA = "en_cola", _("En espera")
        EN_PROCESO = "en_proceso", _("En proceso")
        REVISION = "revision", _("Pendiente de revisión")
        TERMINADO = "terminado", _("Terminado")
        PARCIAL = "parcial", _("Terminado con errores")
        FALLIDO = "fallido", _("Fallido")
        RECHAZADO = "rechazado", _("Rechazado")  # no se ha procesado: ver `motivo`
        CANCELADO = "cancelado", _("Cancelado")
        CADUCADO = (
            "caducado",
            _("Caducado"),
        )  # sin contenido; queda mientras dure su tabla de correspondencias

    ACTIVOS = (Estado.EN_COLA, Estado.EN_PROCESO)  # sus documentos están en la cola o en proceso
    EN_CURSO = (Estado.VALIDANDO, *ACTIVOS)  # enviados y sin terminar
    ACABADOS = (Estado.TERMINADO, Estado.PARCIAL, Estado.FALLIDO, Estado.RECHAZADO)
    AVISAN = (Estado.REVISION, *ACABADOS)  # cuentan como novedad para su propietario

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    propietario = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="trabajos")
    tipo = models.CharField(max_length=10, choices=Tipo)
    estado = models.CharField(max_length=10, choices=Estado, default=Estado.BORRADOR)
    configuracion = models.JSONField(default=dict)
    creado = models.DateTimeField(auto_now_add=True)
    iniciado = models.DateTimeField(null=True)
    terminado = models.DateTimeField(null=True)
    caduca = models.DateTimeField(null=True, db_index=True)
    visto = models.BooleanField(default=False)  # su propietario ya ha consultado el resultado
    # Lotes creados por la API: solo se accede a ellos con el mismo token.
    token = models.ForeignKey("api.Token", models.SET_NULL, null=True, related_name="trabajos")
    idempotencia = models.CharField(max_length=100, blank=True)
    # Cifrado: lo introducido en el asistente y, al enviarlo, los infotipos y las excepciones.
    privado = models.BinaryField(null=True)
    motivo = models.CharField(
        max_length=40, blank=True
    )  # por qué se ha rechazado: ver `errores.MOTIVOS_TRABAJO`

    objects = Trabajos.as_manager()

    class Meta:
        ordering = ["-creado"]  # noqa: RUF012
        indexes = [models.Index(fields=["propietario", "-creado"])]  # noqa: RUF012
        constraints = [  # noqa: RUF012
            # Repetir la creación de un lote con la misma clave no lo duplica.
            models.UniqueConstraint(
                fields=["token", "idempotencia"],
                condition=~models.Q(idempotencia=""),
                name="idempotencia_por_token",
            )
        ]

    def __str__(self):
        return str(self.id)

    @property
    def activo(self) -> bool:
        return self.estado in self.EN_CURSO

    @property
    def mensaje_motivo(self) -> str:
        return MOTIVOS_TRABAJO.get(self.motivo, "")

    @property
    def nuevo(self) -> bool:
        """Ha terminado y su propietario todavía no ha consultado el resultado."""
        return self.estado in self.AVISAN and not self.visto

    @property
    def progreso(self) -> int:
        valores = [100 if d.acabado else d.progreso for d in self.documentos.all()]
        return sum(valores) // len(valores) if valores else 0

    @classmethod
    def borrador(cls, usuario, tipo: "Trabajo.Tipo") -> "Trabajo":
        caduca = timezone.now() + timedelta(hours=leer("retencion").borradores)
        return cls.objects.create(propietario=usuario, tipo=tipo, caduca=caduca)

    def guardar_privado(self, datos: dict) -> None:
        self.privado = cifrar(json.dumps(datos, ensure_ascii=False).encode(), f"{self.pk}:privado")
        self.save(update_fields=["privado"])

    def abrir_privado(self) -> dict:
        return json.loads(descifrar(self.privado, f"{self.pk}:privado")) if self.privado else {}

    def enviar(self, configuracion: dict) -> list:
        """Fija la configuración y pone los documentos en la cola. Cambiarla después no afecta al trabajo.

        Si ya se han comprobado todos los ficheros, reserva el consumo y devuelve los límites superados, si se
        avisa de ellos; si se bloquea, lanza `consumo.LimiteSuperado` y el trabajo sigue sin enviar. Si queda
        alguno por comprobar, el trabajo espera en `VALIDANDO` y lo hace `completar_envio` al terminar.
        """
        fija = configuracion | {s: vars(leer(s)) for s in ("modelo", "lectura", "proceso", "retencion")}
        with transaction.atomic():
            # Bloquea el trabajo: la comprobación de un fichero que termina ahora espera a que se confirme.
            cambiados = Trabajo.objects.filter(pk=self.pk, estado=self.Estado.BORRADOR).update(
                estado=self.Estado.VALIDANDO, configuracion=fija, caduca=None
            )
            if not cambiados:
                raise ValueError("el trabajo ya se ha enviado")
            self.configuracion, self.estado = fija, self.Estado.VALIDANDO
            estados = set(self.documentos.values_list("estado", flat=True))
            if not estados:
                raise ValueError("el trabajo no tiene documentos")
            if Documento.Estado.RECHAZADO in estados:
                raise ValueError("el trabajo tiene ficheros rechazados")
            if Documento.Estado.VALIDANDO in estados:
                from . import consumo

                consumo.reservar(self, anotar=False)  # el número de documentos ya se conoce
                superados = []
            else:
                superados = self._poner_en_cola()
        self.refresh_from_db()
        return superados

    def _poner_en_cola(self) -> list:
        """Reserva el consumo y pone los documentos en la cola. Dentro de una transacción, con el trabajo
        bloqueado. Lanza `consumo.LimiteSuperado` si se bloquea por un límite."""
        from . import consumo
        from .tareas import encolar, turno

        superados = consumo.reservar(self)
        Trabajo.objects.filter(pk=self.pk).update(estado=self.Estado.EN_COLA)
        self.estado = self.Estado.EN_COLA
        if self.tipo == self.Tipo.LOTE:
            turno(self.propietario_id)  # los documentos del lote entran en la cola poco a poco
        else:
            for pk in self.documentos.values_list("pk", flat=True):
                encolar(pk)
        return superados

    def completar_envio(self) -> None:
        """Cuando se han comprobado todos los ficheros de un trabajo enviado, lo pone en la cola o, si se
        rechaza alguno o se supera un límite, lo rechaza entero. Dentro de una transacción, con el trabajo
        bloqueado."""
        from auditoria.models import Operacion
        from auditoria.registro import registrar

        from . import consumo

        if self.documentos.filter(estado=Documento.Estado.RECHAZADO).exists():
            self.rechazar("ficheros_rechazados")
            return
        try:
            with transaction.atomic():
                superados = self._poner_en_cola()
        except consumo.LimiteSuperado as e:
            self.rechazar("limite_superado", limites=[s.clave for s in e.superados])
            return
        if superados:
            registrar(
                Operacion.SUPERAR_LIMITE,
                usuario=self.propietario.username,
                trabajo=self.pk,
                limites=[s.clave for s in superados],
            )

    def rechazar(self, motivo: str, **detalle) -> None:
        """No se procesa ningún documento: se borra su contenido, salvo el nombre de los ficheros para que su
        propietario sepa cuál falla. Dentro de una transacción, con el trabajo bloqueado."""
        from auditoria.models import Operacion, Resultado
        from auditoria.registro import registrar

        from .avisos import por_correo

        ahora = timezone.now()
        horas = self.configuracion.get("retencion", {}).get("resultados") or leer("retencion").resultados
        Trabajo.objects.filter(pk=self.pk).update(
            estado=self.Estado.RECHAZADO,
            motivo=motivo,
            terminado=ahora,
            caduca=ahora + timedelta(hours=horas),
            visto=False,
        )
        self.documentos.filter(estado__in=Documento.PENDIENTES).update(estado=Documento.Estado.CANCELADO)
        Contenido.objects.filter(documento__trabajo=self).exclude(tipo=Contenido.Tipo.NOMBRE).delete()
        self.refresh_from_db()
        registrar(
            Operacion.TERMINAR_TRABAJO,
            Resultado.RECHAZADO,
            usuario=self.propietario.username,
            trabajo=self.pk,
            tipo=self.tipo,
            motivo=motivo,
            **detalle,
        )
        transaction.on_commit(lambda: por_correo(self))

    def cancelar(self) -> bool:
        """Detiene el trabajo y borra su contenido. La tarea en curso se entera en su siguiente avance."""
        from . import consumo

        with transaction.atomic():
            if not Trabajo.objects.filter(
                pk=self.pk, estado__in=[self.Estado.BORRADOR, self.Estado.REVISION, *self.EN_CURSO]
            ).update(
                estado=self.Estado.CANCELADO,
                privado=None,
                terminado=timezone.now(),
                caduca=timezone.now() + timedelta(hours=leer("retencion").resultados),
            ):
                return False
            pendientes = self.documentos.filter(estado__in=[*Documento.PENDIENTES, Documento.Estado.REVISION])
            consumo.anular(*pendientes.values_list("pk", flat=True))
            pendientes.update(estado=Documento.Estado.CANCELADO, ejecucion=None)
            Contenido.objects.filter(documento__trabajo=self).delete()
            Correspondencias.objects.filter(trabajo=self).delete()
        self.refresh_from_db()
        return True

    def anular_reservas(self) -> None:
        """Lo que no llegó a terminar, como un trabajo pendiente de revisión que se borra o caduca, no consume."""
        Consumo.objects.filter(trabajo=self.pk, estado=Consumo.Estado.RESERVADO).update(
            estado=Consumo.Estado.ANULADO
        )

    def caducar(self) -> str:
        """Borra el contenido del trabajo. Si su tabla de correspondencias sigue vigente, queda el trabajo sin
        contenido hasta que caduque la tabla; si no, se borra entero. Devuelve lo que se ha hecho."""
        with transaction.atomic():
            Contenido.objects.filter(documento__trabajo=self).delete()
            self.anular_reservas()
            if Correspondencias.objects.vigentes().filter(trabajo=self).exists():
                Trabajo.objects.filter(pk=self.pk).update(
                    estado=self.Estado.CADUCADO, privado=None, caduca=None
                )
                return "vaciado"
            self.delete()
            return "borrado"

    def cerrar_si_procede(self) -> bool:
        """Da por terminado el trabajo cuando no queda ningún documento pendiente."""
        with transaction.atomic():
            t = Trabajo.objects.select_for_update().get(pk=self.pk)
            estados = set(t.documentos.values_list("estado", flat=True))
            if t.estado not in self.ACTIVOS or estados & set(Documento.PENDIENTES):
                return False
            if Documento.Estado.REVISION in estados:
                horas = t.configuracion["retencion"].get("revision", 24)
                t.estado, t.visto = self.Estado.REVISION, False
                t.caduca = timezone.now() + timedelta(hours=horas)
                t.save(update_fields=["estado", "visto", "caduca"])
                self.refresh_from_db()
                return True
            bien, mal = Documento.Estado.TERMINADO in estados, Documento.Estado.FALLIDO in estados
            t.estado = (
                self.Estado.PARCIAL
                if bien and mal
                else (self.Estado.TERMINADO if bien else self.Estado.FALLIDO)
            )
            t.terminado = timezone.now()
            t.caduca = t.terminado + timedelta(hours=t.configuracion["retencion"]["resultados"])
            t.save(update_fields=["estado", "terminado", "caduca"])
            tabla = Correspondencias.objects.filter(trabajo=t)
            if bien:
                plazo = timedelta(days=t.configuracion["retencion"]["correspondencias"])
                tabla.update(caduca=t.terminado + plazo)
            else:
                tabla.delete()  # no hay ningún resultado al que se refiera
        self.refresh_from_db()
        return True


class Documento(models.Model):
    class Estado(models.TextChoices):
        VALIDANDO = "validando", _("Comprobando")  # antivirus y análisis del fichero: ver `tareas.validar`
        EN_COLA = "en_cola", _("En espera")
        EN_PROCESO = "en_proceso", _("En proceso")
        REVISION = "revision", _("Pendiente de revisión")
        TERMINADO = "terminado", _("Terminado")
        FALLIDO = "fallido", _("Fallido")
        RECHAZADO = "rechazado", _("Rechazado")  # el fichero no se admite: ver `error` y `detalle_error`
        CANCELADO = "cancelado", _("Cancelado")

    PENDIENTES = (Estado.VALIDANDO, Estado.EN_COLA, Estado.EN_PROCESO)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trabajo = models.ForeignKey(Trabajo, models.CASCADE, related_name="documentos")
    orden = models.PositiveIntegerField(default=1)
    estado = models.CharField(max_length=10, choices=Estado, default=Estado.EN_COLA)
    progreso = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=40, blank=True)
    detalle_error = models.JSONField(
        default=dict
    )  # cifras del motivo de un rechazo, como el máximo de páginas
    avisos = models.JSONField(default=list)  # códigos, sin datos del documento
    resumen = models.JSONField(default=dict)  # número de datos por infotipo
    # Control de la ejecución: solo la tarea que tiene el identificador vigente puede guardar el resultado.
    ejecucion = models.UUIDField(null=True)
    intentos = models.PositiveSmallIntegerField(default=0)
    latido = models.DateTimeField(null=True)
    encolado = models.DateTimeField(null=True)
    paginas = models.PositiveIntegerField(default=0)  # las de un PDF, contadas al subirlo
    formato = models.CharField(max_length=10, default="pdf")  # ver `motor.formatos`

    class Meta:
        ordering = ["orden"]  # noqa: RUF012
        constraints = [models.UniqueConstraint(fields=["trabajo", "orden"], name="orden_unico")]  # noqa: RUF012
        indexes = [models.Index(fields=["estado", "latido"])]  # noqa: RUF012

    def __str__(self):
        return f"{self.trabajo_id}/{self.orden}"

    @property
    def acabado(self) -> bool:
        return self.estado not in self.PENDIENTES

    @property
    def mensajes_avisos(self) -> list[str]:
        return [AVISOS[a] for a in self.avisos if a in AVISOS]

    @property
    def mensaje_error(self) -> str:
        if self.estado == self.Estado.RECHAZADO:
            return mensaje_rechazo(self.error, self.detalle_error)
        return MENSAJES.get(self.error, "")

    def guardar(self, tipo: "Contenido.Tipo", datos: bytes | str | list | dict) -> None:
        if isinstance(datos, list | dict):
            datos = json.dumps(datos, ensure_ascii=False)
        if isinstance(datos, str):
            datos = datos.encode()
        cifrado = cifrar(datos, f"{self.pk}:{tipo}")
        # Cada escritura va a un objeto nuevo: el anterior lo apunta en la papelera el trigger, al cambiar la
        # clave, y solo si la transacción se confirma. Así nunca se pisa un objeto que otra fila aún usa.
        if (s3 := almacen.s3()) is None:
            campos = {"datos": cifrado, "clave": None, "tamano": len(cifrado)}
        else:
            campos = {"datos": None, "clave": s3.subir(cifrado), "tamano": len(cifrado)}
        Contenido.objects.update_or_create(documento=self, tipo=tipo, defaults=campos)

    def abrir(self, tipo: "Contenido.Tipo") -> bytes | None:
        """El contenido descifrado, o `None` si no existe. Lanza `almacen.ErrorAlmacen` si el almacén no responde
        y `almacen.ContenidoPerdido` si el objeto ya no está en él."""
        fila = self.contenidos.filter(tipo=tipo).values_list("datos", "clave").first()
        if fila is None:
            return None
        datos, clave = fila
        if clave:
            datos = almacen.requerido().leer(clave)
        return descifrar(bytes(datos), f"{self.pk}:{tipo}")

    def borrar(self, *tipos: "Contenido.Tipo") -> None:
        self.contenidos.filter(tipo__in=tipos).delete()


class Contenido(models.Model):
    """Datos cifrados de un documento. Se accede con `Documento.guardar` y `Documento.abrir`."""

    class Tipo(models.TextChoices):
        NOMBRE = "nombre"  # el nombre del fichero puede contener datos personales
        ORIGINAL = "original"
        DETECCIONES = "detecciones"  # lo detectado, mientras espera la revisión
        REVISION = "revision"  # las detecciones que se aplican, tras la revisión
        RESULTADO = "resultado"
        RESTANTES = "restantes"  # datos que la verificación vuelve a encontrar en el resultado

    # Se borran en cuanto el documento termina, por el motivo que sea.
    TEMPORALES = (Tipo.ORIGINAL, Tipo.DETECCIONES, Tipo.REVISION)

    documento = models.ForeignKey(Documento, models.CASCADE, related_name="contenidos")
    tipo = models.CharField(max_length=20, choices=Tipo)
    # En PostgreSQL (`datos`) o en el almacén de objetos (`clave`), según `ALMACEN_S3_URL` al guardarlo.
    datos = models.BinaryField(null=True)
    clave = models.CharField(max_length=64, null=True, unique=True)
    tamano = models.PositiveBigIntegerField(default=0)  # bytes cifrados

    class Meta:
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(fields=["documento", "tipo"], name="contenido_unico"),
            models.CheckConstraint(
                condition=models.Q(datos__isnull=False, clave__isnull=True)
                | models.Q(datos__isnull=True, clave__isnull=False),
                name="contenido_en_un_sitio",
            ),
        ]

    def __str__(self):
        return f"{self.documento_id}:{self.tipo}"


class ObjetoPorBorrar(models.Model):
    """Objetos del almacén cuyo contenido se ha borrado o sustituido. Los apunta un trigger de PostgreSQL
    (migración 0013) y los borra `almacen.vaciar_papelera`."""

    clave = models.CharField(max_length=64, primary_key=True)
    fecha = models.DateTimeField(db_default=Now())

    def __str__(self):
        return self.clave


class TablasCorrespondencias(models.QuerySet):
    def vigentes(self):
        return self.filter(caduca__gt=timezone.now())


class Correspondencias(models.Model):
    """Relación entre los datos originales y sus seudónimos. Va cifrada y aparte del resultado.

    Se accede con `trabajos.correspondencias`. Solo existe en los trabajos de pseudonimización.
    """

    trabajo = models.OneToOneField(Trabajo, models.CASCADE, primary_key=True, related_name="correspondencias")
    datos = models.BinaryField()
    caduca = models.DateTimeField(null=True, db_index=True)  # vacío hasta que termina el trabajo

    objects = TablasCorrespondencias.as_manager()

    def __str__(self):
        return str(self.trabajo_id)


class Consumo(models.Model):
    """Uso de cada documento. Se reserva al enviar el trabajo, se confirma al terminar y se anula si falla.

    Sobrevive al documento, que se borra al caducar: guarda solo cifras, nunca contenido.
    """

    class Estado(models.TextChoices):
        RESERVADO = "reservado"
        CONSUMIDO = "consumido"
        ANULADO = "anulado"  # falló o se canceló: no cuenta para los límites

    CUENTAN = (Estado.RESERVADO, Estado.CONSUMIDO)

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="consumos")
    trabajo = models.UUIDField(db_index=True)
    documento = models.UUIDField(unique=True)
    fecha = models.DateTimeField(default=timezone.now)
    estado = models.CharField(max_length=10, choices=Estado, default=Estado.RESERVADO)
    documentos = models.PositiveIntegerField(default=1)
    paginas = models.PositiveIntegerField(default=0)
    caracteres = models.PositiveIntegerField(default=0)
    tokens_entrada = models.PositiveIntegerField(default=0)
    tokens_salida = models.PositiveIntegerField(default=0)
    llamadas = models.PositiveIntegerField(default=0)
    segundos = models.FloatField(default=0)
    token = models.UUIDField(null=True, db_index=True)  # si el trabajo se creó con la API
    # Para el cuadro de mando, que debe seguir cuadrando cuando el trabajo ya se ha borrado.
    tipo = models.CharField(max_length=10, blank=True)
    procedimiento = models.CharField(max_length=20, blank=True)
    modo = models.CharField(max_length=20, blank=True)
    infotipos = models.JSONField(default=dict)  # datos ocultados por tipo de dato: solo cifras
    error = models.CharField(max_length=40, blank=True)  # código del error, si ha fallado

    class Meta:
        indexes = [models.Index(fields=["usuario", "fecha"]), models.Index(fields=["fecha"])]  # noqa: RUF012

    def __str__(self):
        return f"{self.usuario_id}:{self.documento}"
