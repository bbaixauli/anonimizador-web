"""Consulta de la auditoría y del consumo, solo para quien tenga el permiso. Las consultas también se auditan.

La lista pagina por la clave del registro y no por desplazamiento: así responde igual de rápido en la primera
página que en la última, aunque haya un año de datos.
"""

import csv
from datetime import datetime, time, timedelta

from django import forms
from django.contrib.auth.decorators import permission_required, user_passes_test
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Sum
from django.http import StreamingHttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_safe

from nucleo.tablas import PROPIOS, Columna, Tabla
from trabajos.models import Consumo
from usuarios.roles import Permiso

from . import cuadro as cifras
from .models import Operacion, Registro, Resultado
from .registro import registrar

auditor = permission_required(Permiso.CONSULTAR_AUDITORIA, raise_exception=True)


def celda(valor) -> str:
    """Evita que la hoja de cálculo interprete como fórmula un valor."""
    texto = "" if valor is None else str(valor)
    return f"'{texto}" if texto.startswith(("=", "+", "-", "@", "\t", "\r")) else texto


class _Eco:
    def write(self, valor):
        return valor


def _csv(nombre: str, filas) -> StreamingHttpResponse:
    """CSV con «;» y marca de orden para Excel en español, generado mientras se descarga."""
    escritor = csv.writer(_Eco(), delimiter=";")

    def generar():
        yield "﻿"
        for fila in filas:
            yield escritor.writerow([celda(v) for v in fila])

    return StreamingHttpResponse(
        generar(),
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


class Periodo(forms.Form):
    desde = forms.DateField(
        label=gettext_lazy("Desde"), required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    hasta = forms.DateField(
        label=gettext_lazy("Hasta"), required=False, widget=forms.DateInput(attrs={"type": "date"})
    )

    def limites(self) -> tuple[datetime | None, datetime | None]:
        """El periodo, con los dos días incluidos, en la hora local."""
        d = self.cleaned_data if self.is_valid() else {}
        zona = timezone.get_current_timezone()
        desde = datetime.combine(d["desde"], time.min, zona) if d.get("desde") else None
        hasta = datetime.combine(d["hasta"] + timedelta(days=1), time.min, zona) if d.get("hasta") else None
        return desde, hasta

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["desde"] > datos["hasta"]:
            self.add_error("hasta", _("No puede ser anterior a «Desde»."))
        return datos


class FiltroAuditoria(Periodo):
    usuario = forms.CharField(label=gettext_lazy("Usuario"), required=False, max_length=150)
    operacion = forms.ChoiceField(
        label=gettext_lazy("Operación"),
        required=False,
        choices=[("", gettext_lazy("Todas")), *Operacion.choices],
    )
    resultado = forms.ChoiceField(
        label=gettext_lazy("Resultado"),
        required=False,
        choices=[("", gettext_lazy("Todos")), *Resultado.choices],
    )
    field_order = ("usuario", "operacion", "resultado", "desde", "hasta")

    def registros(self):
        consulta = Registro.objects.order_by("-pk")
        if not self.is_valid():
            return consulta.none()
        d = self.cleaned_data
        desde, hasta = self.limites()
        if d["usuario"]:
            consulta = consulta.filter(usuario=d["usuario"].strip())
        if d["operacion"]:
            consulta = consulta.filter(operacion=d["operacion"])
        if d["resultado"]:
            consulta = consulta.filter(resultado=d["resultado"])
        if desde:
            consulta = consulta.filter(fecha__gte=desde)
        if hasta:
            consulta = consulta.filter(fecha__lt=hasta)
        return consulta


def _detalle(r: Registro) -> str:
    return ", ".join(f"{k}: {v}" for k, v in r.detalle.items())


@auditor
@require_safe
def auditoria(request):
    # La página, el orden y el tamaño no son filtros: sin filtros no hace falta el resumen.
    filtrado = any(k not in (*PROPIOS, "formato") for k in request.GET)
    filtro = FiltroAuditoria(request.GET if filtrado else None)
    registros = filtro.registros() if filtrado else Registro.objects.order_by("-pk")
    exportar = request.GET.get("formato") == "csv"
    if request.method == "GET":
        registrar(
            Operacion.EXPORTAR_AUDITORIA if exportar else Operacion.CONSULTAR_AUDITORIA,
            request=request,
            vista="auditoria",
        )
    if exportar:
        filas = (
            [
                timezone.localtime(r.fecha).strftime("%Y-%m-%d %H:%M:%S"),
                r.usuario,
                r.direccion,
                r.nombre_operacion,
                r.get_resultado_display(),
                r.trabajo,
                _detalle(r),
            ]
            for r in registros.iterator(chunk_size=2000)
        )
        cabecera = [
            _("Fecha"),
            _("Usuario"),
            _("Dirección IP"),
            _("Operación"),
            _("Resultado"),
            _("Trabajo"),
            _("Detalle"),
        ]
        return _csv("auditoria.csv", _con_cabecera(cabecera, filas))
    listado = Tabla(
        request,
        registros,
        [
            Columna(_("Fecha"), "fecha"),
            Columna(_("Usuario"), "usuario"),
            Columna(_("Operación"), "operacion"),
            Columna(_("Resultado"), "resultado"),
            Columna(_("Detalle")),
        ],
        "-fecha",
    )
    parametros = request.GET.copy()
    for propio in PROPIOS:
        parametros.pop(propio, None)
    contexto = {
        "filtro": filtro,
        "tabla": listado,
        "registros": [(r, _detalle(r)) for r in listado.pagina],
        "parametros": parametros.urlencode(),
        "resumen": _resumen(registros) if filtrado else None,
    }
    return render(request, "auditoria/lista.html", contexto)


def _resumen(registros) -> list[tuple[str, str, int]]:
    """Registros por operación y resultado de lo filtrado."""
    operaciones, resultados = dict(Operacion.choices), dict(Resultado.choices)
    grupos = registros.order_by().values("operacion", "resultado").annotate(n=Count("pk")).order_by("-n")[:30]
    return [
        (operaciones.get(g["operacion"], g["operacion"]), resultados.get(g["resultado"], ""), g["n"])
        for g in grupos
    ]


def _con_cabecera(cabecera, filas):
    yield cabecera
    yield from filas


@auditor
@require_safe
def consumo(request):
    """Consumo por usuario en un periodo. Solo cuenta lo que ha terminado correctamente."""
    filtro = Periodo(request.GET or None)
    desde, hasta = filtro.limites() if request.GET else (None, None)
    consumos = Consumo.objects.filter(estado=Consumo.Estado.CONSUMIDO)
    if desde:
        consumos = consumos.filter(fecha__gte=desde)
    if hasta:
        consumos = consumos.filter(fecha__lt=hasta)
    medidas = {
        "documentos": Count("pk"),
        "trabajos": Count("trabajo", distinct=True),
        "paginas": Sum("paginas"),
        "caracteres": Sum("caracteres"),
        "tokens_entrada": Sum("tokens_entrada"),
        "tokens_salida": Sum("tokens_salida"),
        "segundos": Sum("segundos"),
    }
    filas = list(consumos.values("usuario__username").annotate(**medidas).order_by("usuario__username"))
    total = consumos.aggregate(**medidas)
    exportar = request.GET.get("formato") == "csv"
    if request.method == "GET":
        registrar(
            Operacion.EXPORTAR_AUDITORIA if exportar else Operacion.CONSULTAR_AUDITORIA,
            request=request,
            vista="consumo",
        )
    claves = list(medidas)
    if exportar:
        cabecera = [_("Usuario"), _("Documentos"), _("Trabajos"), _("Páginas"), _("Caracteres"),
                    _("Tokens de entrada"), _("Tokens de salida"), _("Segundos")]  # fmt: skip
        datos = [[f["usuario__username"], *(round(f[k] or 0) for k in claves)] for f in filas]
        return _csv("consumo.csv", [cabecera, *datos, [_("Total"), *(round(total[k] or 0) for k in claves)]])

    def mostrar(f: dict) -> dict:
        tokens = (f["tokens_entrada"] or 0) + (f["tokens_salida"] or 0)
        return f | {"tokens": tokens, "horas": f"{(f['segundos'] or 0) / 3600:.2f}".replace(".", ",")}

    return render(
        request,
        "auditoria/consumo.html",
        {
            "filtro": filtro,
            "filas": [mostrar(f) for f in filas],
            "total": mostrar(total),
            "parametros": request.GET.urlencode(),
        },
    )


class FiltroCuadro(Periodo):
    grupo = forms.ChoiceField(label=gettext_lazy("Grupo"), required=False)

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.fields["grupo"].choices = [
            ("", gettext_lazy("Todos")),
            *((g, g) for g in Group.objects.order_by("name").values_list("name", flat=True)),
        ]


def _ve_el_cuadro(u):
    if u.has_perm(Permiso.CONSULTAR_AUDITORIA) or u.has_perm(Permiso.ADMINISTRAR):
        return True
    raise PermissionDenied


@user_passes_test(_ve_el_cuadro)
@require_safe
def cuadro(request):
    """Uso y estado del sistema. Por defecto, los últimos 30 días."""
    hoy = timezone.localdate()
    filtro = FiltroCuadro(
        request.GET or {"desde": (hoy - timedelta(days=29)).isoformat(), "hasta": hoy.isoformat()}
    )
    desde, hasta = filtro.limites()
    grupo = filtro.cleaned_data.get("grupo", "") if filtro.is_valid() else ""
    if request.method == "GET" and not request.headers.get("HX-Request"):
        registrar(Operacion.CONSULTAR_AUDITORIA, request=request, vista="cuadro")
    return render(request, "auditoria/cuadro.html", {"filtro": filtro, **cifras.cifras(desde, hasta, grupo)})
