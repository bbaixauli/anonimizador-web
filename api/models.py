import hashlib
import ipaddress
import json
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from nucleo.cifrado import cifrar, descifrar

PREFIJO = "anon_"


def resumen(token: str) -> str:
    """Hash del token. Tiene 256 bits aleatorios: no hace falta una función lenta como para las contraseñas."""
    return hashlib.sha256(token.encode()).hexdigest()


class Tokens(models.QuerySet):
    def de(self, usuario):
        return self.filter(propietario=usuario)


class Token(models.Model):
    """Acceso a la API para procesar lotes con una configuración fijada al crearlo.

    Solo se guarda el hash del token, que se muestra una vez. La configuración pública va en `configuracion`; los
    tipos de dato y las excepciones, que pueden contener nombres, van cifrados en `privado`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    propietario = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="tokens")
    nombre = models.CharField(max_length=100)
    inicio = models.CharField(max_length=12)  # primeros caracteres, para reconocerlo
    hash = models.CharField(max_length=64, unique=True)
    creado = models.DateTimeField(auto_now_add=True)
    caduca = models.DateTimeField()
    revocado = models.DateTimeField(null=True)
    usado = models.DateTimeField(null=True)
    direcciones = models.JSONField(default=list)  # redes permitidas; vacía: cualquiera
    documentos_dia = models.PositiveIntegerField(default=0)  # 0: sin límite propio
    documentos_mes = models.PositiveIntegerField(default=0)
    configuracion = models.JSONField(default=dict)
    privado = models.BinaryField()

    objects = Tokens.as_manager()

    class Meta:
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(fields=["propietario", "nombre"], name="token_nombre_unico")
        ]

    def __str__(self):
        return f"{self.nombre} ({self.inicio}…)"

    @classmethod
    def crear(cls, propietario, privado: dict, **campos) -> tuple["Token", str]:
        """Devuelve el token guardado y su valor, que no se puede volver a obtener."""
        valor = PREFIJO + secrets.token_urlsafe(32)
        t = cls(propietario=propietario, inicio=valor[:12], hash=resumen(valor), **campos)
        t.privado = cifrar(json.dumps(privado, ensure_ascii=False).encode(), f"token:{t.id}")
        t.save()
        return t, valor

    def abrir_privado(self) -> dict:
        return json.loads(descifrar(bytes(self.privado), f"token:{self.id}"))

    @property
    def vigente(self) -> bool:
        return self.revocado is None and self.caduca > timezone.now()

    def admite(self, direccion: str | None) -> bool:
        if not self.direcciones:
            return True
        if not direccion:
            return False
        ip = ipaddress.ip_address(direccion)
        return any(ip in ipaddress.ip_network(red, strict=False) for red in self.direcciones)
