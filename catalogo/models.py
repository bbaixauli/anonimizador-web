import json
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from nucleo.cifrado import cifrar, descifrar


class Elementos(models.QuerySet):
    def visibles(self, usuario):
        """Los globales y los propios de la persona."""
        return self.filter(Q(propietario__isnull=True) | Q(propietario=usuario))

    def del_ambito(self, usuario):
        """Los globales si `usuario` es None; si no, solo los suyos."""
        return self.filter(propietario__isnull=True) if usuario is None else self.filter(propietario=usuario)


class Elemento(models.Model):
    """Algo que se guarda para reutilizarlo en los asistentes. Sin propietario, es global."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    propietario = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, null=True, related_name="+")
    nombre = models.CharField(max_length=100)
    modificado = models.DateTimeField(auto_now=True)
    # Cifrada: puede contener nombres de personas, como una lista de términos o de excepciones.
    definicion = models.BinaryField()

    objects = Elementos.as_manager()

    class Meta:
        abstract = True
        ordering = ["nombre"]  # noqa: RUF012

    def __str__(self):
        return self.nombre

    def _contexto(self) -> str:
        return f"{self._meta.label_lower}:{self.pk}"

    def abrir(self) -> dict:
        return json.loads(descifrar(self.definicion, self._contexto())) if self.definicion else {}

    def poner(self, datos: dict) -> None:
        self.definicion = cifrar(json.dumps(datos, ensure_ascii=False).encode(), self._contexto())


class InfotipoPropio(Elemento):
    etiqueta = models.CharField(max_length=12)
    activo = models.BooleanField(default=True)

    class Meta(Elemento.Meta):
        verbose_name = "infotipo propio"
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(
                fields=["propietario", "nombre"], name="infotipo_nombre_unico", nulls_distinct=False
            )
        ]

    @property
    def codigo(self) -> str:
        return f"PROPIO_{self.pk.hex[:12].upper()}"


class ListaExcepciones(Elemento):
    """Términos que no se transforman. La definición contiene los términos y las opciones de coincidencia."""

    class Meta(Elemento.Meta):
        verbose_name = "lista de excepciones"
        verbose_name_plural = "listas de excepciones"
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(
                fields=["propietario", "nombre"], name="lista_nombre_unico", nulls_distinct=False
            )
        ]

    def excepciones(self) -> list[dict]:
        """En el formato de `motor.analisis.Excepcion`, para guardarlas en el trabajo."""
        d = self.abrir()
        opciones = {k: d.get(k, False) for k in ("mayusculas", "tildes")} | {
            "completa": d.get("completa", True)
        }
        return [
            opciones | {"termino": t, "infotipos": d.get("infotipos") or None} for t in d.get("terminos", [])
        ]


class Perfil(Elemento):
    """Qué ocultar, para elegirlo en los asistentes: tipos de dato, listas de excepciones y otras excepciones."""

    class Meta(Elemento.Meta):
        verbose_name_plural = "perfiles"
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(
                fields=["propietario", "nombre"], name="perfil_nombre_unico", nulls_distinct=False
            )
        ]


class PerfilPorDefecto(models.Model):
    """El perfil que se propone en los asistentes: el de la persona o, si no ha elegido, el del sistema."""

    # Sin usuario, es el del sistema, que debe ser un perfil global.
    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, models.CASCADE, null=True, related_name="+")
    perfil = models.ForeignKey(Perfil, models.CASCADE, related_name="+")

    class Meta:
        constraints = [  # noqa: RUF012
            models.UniqueConstraint(fields=["usuario"], name="un_perfil_por_defecto", nulls_distinct=False)
        ]

    @classmethod
    def de(cls, usuario) -> Perfil | None:
        filas = {
            x.usuario_id: x.perfil
            for x in cls.objects.filter(Q(usuario=usuario) | Q(usuario__isnull=True)).select_related("perfil")
        }
        return filas.get(usuario.pk) or filas.get(None)

    @classmethod
    def poner(cls, usuario, perfil: Perfil | None) -> None:
        """`usuario` None fija el del sistema; `perfil` None lo quita."""
        if perfil is None:
            cls.objects.filter(usuario=usuario).delete()
        else:
            cls.objects.update_or_create(usuario=usuario, defaults={"perfil": perfil})
