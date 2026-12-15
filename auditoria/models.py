from django.db import models
from django.utils.translation import gettext_lazy as _


class Operacion(models.TextChoices):
    ENTRAR = "entrar", _("Entrar")
    SALIR = "salir", _("Salir")
    ACCESO_DENEGADO = "acceso_denegado", _("Acceso denegado")
    CREAR_TRABAJO = "crear_trabajo", _("Crear un trabajo")
    TERMINAR_TRABAJO = "terminar_trabajo", _("Terminar un trabajo")
    CANCELAR_TRABAJO = "cancelar_trabajo", _("Cancelar un trabajo")
    DESCARGAR_RESULTADO = "descargar_resultado", _("Descargar un resultado")
    DESCARGAR_CORRESPONDENCIAS = "descargar_correspondencias", _("Descargar la tabla de correspondencias")
    BORRAR_CORRESPONDENCIAS = "borrar_correspondencias", _("Borrar la tabla de correspondencias")
    CADUCAR_CORRESPONDENCIAS = (
        "caducar_correspondencias",
        _("Eliminar las tablas de correspondencias caducadas"),
    )
    CREAR_INFOTIPO = "crear_infotipo", _("Crear un tipo de dato")
    CAMBIAR_INFOTIPO = "cambiar_infotipo", _("Modificar un tipo de dato")
    BORRAR_INFOTIPO = "borrar_infotipo", _("Borrar un tipo de dato")
    CREAR_LISTA = "crear_lista", _("Crear una lista de excepciones")
    CAMBIAR_LISTA = "cambiar_lista", _("Modificar una lista de excepciones")
    BORRAR_LISTA = "borrar_lista", _("Borrar una lista de excepciones")
    CREAR_PERFIL = "crear_perfil", _("Crear un perfil")
    CAMBIAR_PERFIL = "cambiar_perfil", _("Modificar un perfil")
    BORRAR_PERFIL = "borrar_perfil", _("Borrar un perfil")
    RECHAZAR_FICHERO = "rechazar_fichero", _("Rechazar un fichero subido")
    SUPERAR_LIMITE = "superar_limite", _("Superar un límite de uso")
    PERFIL_POR_DEFECTO = "perfil_por_defecto", _("Cambiar el perfil por defecto")
    CAMBIAR_CONFIGURACION = "cambiar_configuracion", _("Cambiar la configuración")
    COMPROBAR_CONEXION = "comprobar_conexion", _("Comprobar una conexión")
    CADUCAR_AUDITORIA = "caducar_auditoria", _("Eliminar la auditoría caducada")
    CADUCAR_TRABAJOS = "caducar_trabajos", _("Eliminar los trabajos caducados")
    BORRAR_TRABAJO = "borrar_trabajo", _("Borrar un trabajo")
    LIMPIAR_TEMPORALES = "limpiar_temporales", _("Eliminar contenidos y ficheros temporales abandonados")
    CREAR_TOKEN = "crear_token", _("Crear un token de la API")
    REVOCAR_TOKEN = "revocar_token", _("Revocar un token de la API")
    REVISAR_TRABAJO = "revisar_trabajo", _("Revisar las detecciones de un trabajo")
    CONSULTAR_AUDITORIA = "consultar_auditoria", _("Consultar la auditoría")
    EXPORTAR_AUDITORIA = "exportar_auditoria", _("Exportar la auditoría")


class Resultado(models.TextChoices):
    CORRECTO = "correcto", _("Correcto")
    RECHAZADO = "rechazado", _("Rechazado")
    ERROR = "error", _("Error")


class Registro(models.Model):
    """Quién hizo qué y cuándo. Usa `auditoria.registrar`, que impide guardar datos de los documentos.

    La cuenta de base de datos de la aplicación solo puede insertar y consultar: ver `permisos_bd`.
    """

    fecha = models.DateTimeField(auto_now_add=True, db_index=True)
    # Se guarda el nombre, no una relación: el registro no cambia aunque se elimine la cuenta.
    usuario = models.CharField(max_length=150, blank=True)
    direccion = models.GenericIPAddressField("dirección IP", null=True)
    operacion = models.CharField("operación", max_length=40)  # valores de Operacion
    resultado = models.CharField(max_length=10, choices=Resultado)
    trabajo = models.UUIDField(null=True)
    detalle = models.JSONField(default=dict)

    class Meta:
        verbose_name = "registro de auditoría"
        verbose_name_plural = "registros de auditoría"
        ordering = ["-fecha", "-pk"]  # noqa: RUF012
        indexes = [  # noqa: RUF012
            models.Index(fields=["usuario", "-fecha"]),
            models.Index(fields=["operacion", "-fecha"]),
        ]

    def __str__(self):
        return f"{self.fecha:%d/%m/%Y %H:%M} {self.usuario} {self.nombre_operacion}"

    @property
    def nombre_operacion(self) -> str:
        return Operacion(self.operacion).label if self.operacion in Operacion else self.operacion
