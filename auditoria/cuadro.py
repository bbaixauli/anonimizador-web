"""Cifras del cuadro de mando. Salen de `Consumo`, que sobrevive a los trabajos y nunca guarda contenido.

Las de uso cuentan, como el informe de consumo, solo lo que ha terminado correctamente. Los errores son los
documentos anulados con un código de error; los cancelados, los anulados sin él.
"""

from collections import Counter
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Aggregate, Avg, Count, FloatField, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from api.models import Token
from catalogo.predefinidos import GRUPOS
from motor.sustitucion import Modo, Procedimiento
from parametros.valores import leer
from trabajos import consumo as uso
from trabajos.errores import MENSAJES
from trabajos.models import Consumo, Documento, Trabajo

UMBRAL = 0.8  # a partir de qué parte de un límite se avisa


class Percentil(Aggregate):
    function = "percentile_cont"
    template = "%(function)s(%(fraccion)s) WITHIN GROUP (ORDER BY %(expressions)s)"
    output_field = FloatField()

    def __init__(self, expresion, fraccion: float):
        super().__init__(expresion, fraccion=float(fraccion))


NOMBRES = {
    "procedimiento": {
        Procedimiento.ANONIMIZAR: gettext_lazy("Anonimizar"),
        Procedimiento.PSEUDONIMIZAR: gettext_lazy("Pseudonimizar"),
    },
    "modo": {
        Modo.ENMASCARAR: gettext_lazy("Enmascarar"),
        Modo.TOKENIZAR: gettext_lazy("Indicar el tipo de dato"),
        Modo.SUSTITUIR: gettext_lazy("Datos ficticios"),
    },
    "tipo": dict(Trabajo.Tipo.choices),
}


def consumos(desde, hasta, grupo: str = ""):
    q = Consumo.objects.all()
    if desde:
        q = q.filter(fecha__gte=desde)
    if hasta:
        q = q.filter(fecha__lt=hasta)
    if grupo:
        q = q.filter(usuario__groups__name=grupo)
    return q


def barras(filas: list[tuple[str, int]]) -> list[dict]:
    """Filas para un gráfico de barras: la mayor ocupa todo el ancho."""
    mayor = max((v for _, v in filas), default=0) or 1
    return [{"nombre": n, "valor": v, "ancho": round(100 * v / mayor, 1)} for n, v in filas]


def _por(hechos, campo: str) -> list[dict]:
    filas = hechos.values(campo).annotate(n=Count("pk")).order_by("-n", campo)
    return barras([(str(NOMBRES[campo].get(f[campo], f[campo] or "—")), f["n"]) for f in filas])


def _por_infotipo(hechos) -> list[dict]:
    nombres = {c: str(n) for _g, infotipos in GRUPOS for c, n in infotipos.items()}
    total = Counter()
    for datos in hechos.values_list("infotipos", flat=True).iterator(chunk_size=2000):
        total.update(datos)
    return barras([(nombres.get(c, _("Propio: %(c)s") % {"c": c}), n) for c, n in total.most_common()])


def _por_dia(hechos, desde, hasta) -> list[dict]:
    zona = timezone.get_current_timezone()
    cuenta = dict(
        hechos.annotate(dia=TruncDate("fecha", tzinfo=zona))
        .values("dia")
        .annotate(n=Count("pk"))
        .values_list("dia", "n")
    )
    if not cuenta and not desde:
        return []
    primero = timezone.localdate(desde) if desde else min(cuenta)
    ultimo = timezone.localdate(hasta - timedelta(microseconds=1)) if hasta else timezone.localdate()
    dias = []
    while primero <= ultimo and len(dias) < 400:
        dias.append(primero)
        primero += timedelta(days=1)
    mayor = max(cuenta.values(), default=0) or 1
    return [
        {
            "dia": d,
            "valor": cuenta.get(d, 0),
            "alto": (a := round(100 * cuenta.get(d, 0) / mayor, 1)),
            "y": 100 - a,
            "x": 10 * i + 1,
        }
        for i, d in enumerate(dias)
    ]


def _errores(anulados) -> list[dict]:
    filas = anulados.exclude(error="").values("error").annotate(n=Count("pk")).order_by("-n", "error")
    return [{"codigo": f["error"], "valor": f["n"], "mensaje": MENSAJES.get(f["error"], "")} for f in filas]


def _cola() -> dict:
    pendientes = Documento.objects.filter(estado__in=Documento.PENDIENTES)
    cuenta = dict(pendientes.values("estado").annotate(n=Count("pk")).values_list("estado", "n"))
    return {
        "en_cola": cuenta.get(Documento.Estado.EN_COLA, 0),
        "en_proceso": cuenta.get(Documento.Estado.EN_PROCESO, 0),
        "trabajos": Trabajo.objects.filter(
            estado__in=(Trabajo.Estado.EN_COLA, Trabajo.Estado.EN_PROCESO)
        ).count(),
        "personas": pendientes.values("trabajo__propietario").distinct().count(),
    }


def _proximos() -> list[dict]:
    """Límites con más del `UMBRAL` ya consumido en el periodo actual: de todo el sistema, de cada persona y de
    cada token. Como al aplicarlos, cuentan también las reservas."""
    limites, filas = leer("limites"), []
    if limites.activos:
        for clave, limite in vars(limites).items():
            if not isinstance(limite, int) or isinstance(limite, bool) or not limite or clave.count("_") != 2:
                continue
            ambito, medida, periodo = clave.split("_")
            recientes = Consumo.objects.filter(fecha__gte=uso.inicio(periodo), estado__in=Consumo.CUENTAN)
            if ambito == "sistema":
                actuales = [(_("Toda la aplicación"), uso.totales(recientes)[medida])]
            else:
                por_usuario = recientes.values("usuario__username").annotate(
                    documentos=Count("pk"),
                    paginas=Sum("paginas"),
                    tokens=Sum("tokens_entrada") + Sum("tokens_salida"),
                )
                actuales = [(f["usuario__username"], f[medida] or 0) for f in por_usuario]
            filas += [
                _limite(quien, medida, periodo, actual, limite)
                for quien, actual in actuales
                if actual >= UMBRAL * limite
            ]
    vigentes = Token.objects.filter(revocado__isnull=True, caduca__gt=timezone.now()).filter(
        Q(documentos_dia__gt=0) | Q(documentos_mes__gt=0)
    )
    for t in vigentes.select_related("propietario"):
        for periodo, limite in (("dia", t.documentos_dia), ("mes", t.documentos_mes)):
            if limite:
                actual = uso.totales(Consumo.objects.filter(token=t.pk, fecha__gte=uso.inicio(periodo)))[
                    "documentos"
                ]
                if actual >= UMBRAL * limite:
                    quien = _("Token «%(t)s» de %(u)s") % {"t": t.nombre, "u": t.propietario.username}
                    filas.append(_limite(quien, "documentos", periodo, actual, limite))
    return sorted(filas, key=lambda f: -f["parte"])


def _limite(quien, medida, periodo, actual, limite) -> dict:
    return {
        "quien": quien,
        "medida": uso.MEDIDAS[medida],
        "periodo": uso.PERIODOS[periodo],
        "actual": actual,
        "limite": limite,
        "parte": round(100 * actual / limite),
        "agotado": actual >= limite,
    }


def cifras(desde, hasta, grupo: str = "") -> dict:
    todos = consumos(desde, hasta, grupo)
    hechos = todos.filter(estado=Consumo.Estado.CONSUMIDO)
    anulados = todos.filter(estado=Consumo.Estado.ANULADO)
    total = hechos.aggregate(
        documentos=Count("pk"),
        trabajos=Count("trabajo", distinct=True),
        usuarios=Count("usuario", distinct=True),
        paginas=Sum("paginas"),
        caracteres=Sum("caracteres"),
        tokens_entrada=Sum("tokens_entrada"),
        tokens_salida=Sum("tokens_salida"),
        llamadas=Sum("llamadas"),
        segundos=Sum("segundos"),
        api=Count("pk", filter=Q(token__isnull=False)),
    )
    total = {k: v or 0 for k, v in total.items()}
    total["tokens"] = total["tokens_entrada"] + total["tokens_salida"]
    tiempos = hechos.aggregate(
        media=Avg("segundos"),
        mediana=Percentil("segundos", 0.5),
        p95=Percentil("segundos", 0.95),
        maximo=Max("segundos"),
    )
    fallidos = anulados.exclude(error="").count()
    return {
        "total": total,
        "fallidos": fallidos,
        "cancelados": anulados.filter(error="").count(),
        "tasa_error": round(100 * fallidos / (fallidos + total["documentos"]), 1) if fallidos else 0,
        "tiempos": {k: round(v, 1) if v is not None else None for k, v in tiempos.items()},
        "por_dia": (por_dia := _por_dia(hechos, desde, hasta)),
        "ancho_dias": 10 * len(por_dia),
        "desgloses": [
            (_("Por procedimiento"), _("Documentos"), _por(hechos, "procedimiento")),
            (_("Por forma de ocultar"), _("Documentos"), _por(hechos, "modo")),
            (_("Por tipo de trabajo"), _("Documentos"), _por(hechos, "tipo")),
            (_("Datos ocultados por tipo de dato"), _("Datos"), _por_infotipo(hechos)),
        ],
        "errores": _errores(anulados),
        "cola": _cola(),
        "proximos": _proximos(),
        "personas_con_cuenta": get_user_model().objects.filter(is_active=True).count(),
    }
