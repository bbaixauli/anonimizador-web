from django.apps import AppConfig


class TrabajosConfig(AppConfig):
    name = "trabajos"
    verbose_name = "trabajos"

    def ready(self):
        from .documentos import procesar_documento
        from .procesadores import PROCESADORES
        from .proceso import procesar_texto

        PROCESADORES["texto"] = procesar_texto
        PROCESADORES["documento"] = procesar_documento
        PROCESADORES["lote"] = procesar_documento  # cada documento del lote, por separado
