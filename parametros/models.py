from django.conf import settings
from django.db import models


class Parametro(models.Model):
    """Valor distinto del predeterminado. Las definiciones están en `secciones.py`."""

    clave = models.CharField(max_length=80, primary_key=True)
    valor = models.JSONField()
    modificado = models.DateTimeField(auto_now=True)
    por = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name="+")

    def __str__(self):
        return self.clave
