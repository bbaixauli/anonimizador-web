"""Uso de la aplicación y límites.

Cada documento reserva su consumo al enviar el trabajo. Así, dos envíos simultáneos no pueden superar un límite:
la comprobación y la reserva se hacen con el usuario y el sistema bloqueados. Al terminar se anotan las cifras
reales; si el documento falla o se cancela, la reserva se anula y no cuenta.
"""

from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from motor.llm import Uso
from parametros.valores import leer

from .models import Consumo, Documento, Trabajo

MEDIDAS = {
    "documentos": _("Documentos"),
    "paginas": _("Páginas"),
    "tokens": _("Tokens del modelo"),
}
PERIODOS = {"dia": _("hoy"), "mes": _("este mes")}
BLOQUEO_SISTEMA = 0x616E6F6E  # clave del bloqueo consultivo de PostgreSQL para los límites del sistema


@dataclass(frozen=True)
class Superado:
    clave: str  # ámbito_medida_periodo, como el parámetro: usuario_documentos_dia

    @property
    def mensaje(self) -> str:
        ambito, medida, periodo = self.clave.split("_")
        quien = {"usuario": _("tuyo"), "token": _("del token")}.get(ambito, _("de toda la aplicación"))
        return _("Se supera el límite %(quien)s de %(medida)s de %(periodo)s.") % {
            "quien": quien,
            "medida": str(MEDIDAS[medida]).lower(),
            "periodo": str(PERIODOS[periodo]),
        }


class LimiteSuperado(Exception):
    def __init__(self, superados: list[Superado]):
        super().__init__(", ".join(s.clave for s in superados))
        self.superados = superados


def inicio(periodo: str, ahora: datetime | None = None) -> datetime:
    ahora = timezone.localtime(ahora)
    dia = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    return dia if periodo == "dia" else dia.replace(day=1)


def totales(consumos) -> dict[str, int]:
    """Documentos, páginas, caracteres, tokens y segundos de los consumos que cuentan."""
    r = consumos.filter(estado__in=Consumo.CUENTAN).aggregate(
        documentos=Count("pk"),
        paginas=Sum("paginas"),
        caracteres=Sum("caracteres"),
        tokens_entrada=Sum("tokens_entrada"),
        tokens_salida=Sum("tokens_salida"),
        segundos=Sum("segundos"),
    )
    r = {k: v or 0 for k, v in r.items()}
    r["tokens"] = r["tokens_entrada"] + r["tokens_salida"]
    return r


def _superados(usuario_id, documentos: int, paginas: int) -> list[Superado]:
    limites, superados = vars(leer("limites")), []
    for clave, limite in limites.items():
        if not isinstance(limite, int) or isinstance(limite, bool) or not limite or clave.count("_") != 2:
            continue
        ambito, medida, periodo = clave.split("_")
        consumos = Consumo.objects.filter(fecha__gte=inicio(periodo))
        if ambito == "usuario":
            consumos = consumos.filter(usuario_id=usuario_id)
        actual = totales(consumos)[medida]
        nuevo = {"documentos": documentos, "paginas": paginas, "tokens": 0}[medida]
        # Los tokens no se conocen de antemano: basta con que no se haya llegado ya al límite.
        if (actual + nuevo > limite) if nuevo else (actual >= limite):
            superados.append(Superado(clave))
    return superados


def reservar(trabajo: Trabajo, *, anotar: bool = True) -> list[Superado]:
    """Reserva el consumo de los documentos del trabajo. Debe llamarse dentro de una transacción.

    En modo bloqueo, si se supera algún límite lanza `LimiteSuperado` y no reserva nada. En modo aviso,
    reserva y devuelve los límites superados. Con `anotar` falso solo comprueba los límites que bloquean, sin
    reservar: sirve antes de conocer las páginas, para no aceptar un trabajo que ya supera el número de
    documentos.
    """
    documentos = list(trabajo.documentos.values_list("pk", "paginas"))
    superados = []
    configuracion = leer("limites")
    if configuracion.activos:
        get_user_model().objects.select_for_update().filter(pk=trabajo.propietario_id).exists()
        with connection.cursor() as c:
            c.execute("SELECT pg_advisory_xact_lock(%s)", [BLOQUEO_SISTEMA])
        superados = _superados(trabajo.propietario_id, len(documentos), sum(p for _, p in documentos))
        if superados and configuracion.modo == "bloqueo":
            raise LimiteSuperado(superados)
    if trabajo.token_id:
        # Los límites propios de un token se aplican siempre y bloquean.
        token = trabajo.token
        type(token).objects.select_for_update().filter(pk=token.pk).exists()
        propios = [
            Superado(f"token_documentos_{periodo}")
            for periodo, limite in (("dia", token.documentos_dia), ("mes", token.documentos_mes))
            if limite
            and totales(Consumo.objects.filter(token=token.pk, fecha__gte=inicio(periodo)))["documentos"]
            + len(documentos)
            > limite
        ]
        if propios:
            raise LimiteSuperado(propios)
    if not anotar:
        return []
    Consumo.objects.bulk_create(
        [
            Consumo(
                usuario_id=trabajo.propietario_id,
                trabajo=trabajo.pk,
                documento=pk,
                paginas=p,
                token=trabajo.token_id,
                tipo=trabajo.tipo,
                procedimiento=trabajo.configuracion.get("procedimiento", ""),
                modo=trabajo.configuracion.get("modo", ""),
            )
            for pk, p in documentos
        ]
    )
    return superados


def confirmar(documento: Documento, uso: dict, segundos: float, infotipos: dict | None = None) -> None:
    """Anota lo que ha consumido realmente un documento terminado y cuántos datos de cada tipo ha ocultado."""
    cifras = {k: int(uso.get(k, 0)) for k in ("caracteres", "tokens_entrada", "tokens_salida", "llamadas")}
    if "paginas" in uso:
        cifras["paginas"] = int(uso["paginas"])
    Consumo.objects.update_or_create(
        documento=documento.pk,
        defaults=cifras
        | {"estado": Consumo.Estado.CONSUMIDO, "segundos": segundos, "infotipos": dict(infotipos or {})}
        | {"usuario_id": documento.trabajo.propietario_id, "trabajo": documento.trabajo_id},
    )


def anular(*documentos, error: str = "") -> None:
    """Los documentos que fallan o se cancelan no cuentan para los límites. `error`: el código, si ha fallado."""
    Consumo.objects.filter(documento__in=documentos).exclude(estado=Consumo.Estado.CONSUMIDO).update(
        estado=Consumo.Estado.ANULADO, error=error
    )


def de_uso(*usos: Uso) -> dict:
    """Las cifras del modelo, como las espera `confirmar`."""
    total = Uso()
    for u in usos:
        total.sumar(u)
    return {
        "tokens_entrada": total.tokens_entrada,
        "tokens_salida": total.tokens_salida,
        "llamadas": total.llamadas,
    }


def resumen(usuario) -> list[dict]:
    """Consumo propio de hoy y de este mes, con los límites que se aplican."""
    limites = leer("limites")
    filas = []
    for periodo, nombre in PERIODOS.items():
        mio = totales(Consumo.objects.filter(usuario=usuario, fecha__gte=inicio(periodo)))
        for medida, titulo in MEDIDAS.items():
            limite = getattr(limites, f"usuario_{medida}_{periodo}", 0) if limites.activos else 0
            filas.append({"periodo": nombre, "medida": titulo, "valor": mio[medida], "limite": limite})
    return filas
