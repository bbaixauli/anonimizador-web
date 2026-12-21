import logging

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from trabajos import almacen

log = logging.getLogger(__name__)

EXPLICACION = {
    "versionado": "el bucket tiene versionado: lo borrado quedaría como versión anterior",
    "bloqueo_de_objetos": "el bucket tiene bloqueo de objetos: impediría borrar los documentos a tiempo",
}
# Con el RustFS del compose, la cuenta de la aplicación la crea el servicio rustfs-cuenta antes de migrar. Si ha
# fallado, migrar arranca igualmente (la dependencia es opcional, para poder no usar el perfil almacen).
CUENTA = {
    "InvalidAccessKeyId": "el almacén no conoce la clave ALMACEN_S3_CLAVE",
    "SignatureDoesNotMatch": "ALMACEN_S3_SECRETO no es el secreto de ALMACEN_S3_CLAVE",
}
AYUDA_CUENTA = "; con el RustFS del compose, la cuenta la crea el servicio rustfs-cuenta: mira su log"


class Command(BaseCommand):
    help = (
        "Si hay almacén de objetos (ALMACEN_S3_URL), crea el bucket si no existe, le pone la regla de caducidad "
        "y comprueba que no tiene versionado ni bloqueo de objetos. Se ejecuta tras migrar."
    )

    def handle(self, **options):
        s3 = almacen.s3()
        if s3 is None:
            self.stdout.write("Sin almacén de objetos: el contenido se guarda en la base de datos")
            return
        if settings.ALMACEN_S3_URL.startswith("http://"):
            log.warning(
                "el almacén de objetos se usa sin TLS: solo es aceptable dentro de la red de los contenedores"
            )
        try:
            s3.preparar()
            problemas = s3.problemas()
        except almacen.ErrorAlmacen as e:
            motivo = next((m + AYUDA_CUENTA for codigo, m in CUENTA.items() if str(e).endswith(codigo)), "")
            raise CommandError(
                f"no se puede preparar el almacén de objetos: {e}" + (f" ({motivo})" if motivo else "")
            ) from None
        if problemas:
            raise CommandError("; ".join(EXPLICACION[p] for p in problemas))
        self.stdout.write(
            f"Almacén de objetos preparado: bucket «{s3.bucket}», caducidad de {almacen.CADUCIDAD_DIAS} días"
        )
