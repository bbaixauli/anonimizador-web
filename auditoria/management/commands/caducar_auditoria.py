from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from auditoria.models import Operacion, Registro
from auditoria.registro import registrar
from parametros.valores import leer


class Command(BaseCommand):
    help = (
        "Elimina los registros de auditoría anteriores a un número de días. Necesita la cuenta propietaria "
        "de la base de datos: la de la aplicación no puede borrarlos."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dias", type=int, help="por defecto, los configurados en la aplicación")

    def handle(self, *, dias, **options):
        if dias is None:
            dias = leer("retencion").auditoria
        if dias < 30:
            raise CommandError("la auditoría se conserva al menos 30 días")
        limite = timezone.now() - timedelta(days=dias)
        with transaction.atomic():
            borrados, _ = Registro.objects.filter(fecha__lt=limite).delete()
            if borrados:
                registrar(Operacion.CADUCAR_AUDITORIA, registros=borrados, hasta=limite.date().isoformat())
        self.stdout.write(f"{borrados} registros eliminados")
