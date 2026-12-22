import json
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.db import transaction
from django.db.models import Count
from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from auditoria.models import Operacion
from auditoria.registro import registrar
from catalogo.models import ListaExcepciones
from catalogo.predefinidos import NOMBRES
from motor.aislado import Limite, ejecutar
from motor.formatos import FORMATOS
from motor.limpieza import nombre_de_salida
from nucleo.asistente import estados
from nucleo.sondeo import sondeo
from nucleo.tablas import Columna, Tabla
from usuarios.roles import Permiso

from . import antivirus, avisos, consumo, empaquetado, revision
from . import correspondencias as tabla
from .asistentes import ASISTENTES, limites_superados, repetir_lote
from .formularios import Ficheros
from .graficos import NOMBRES as NOMBRES_GRAFICOS
from .models import Contenido, Correspondencias, Documento, Trabajo

usuario = permission_required(Permiso.CREAR_TRABAJOS, raise_exception=True)


def propio(request, pk) -> Trabajo:
    """El trabajo, solo si es de quien lo pide. Si no, la respuesta es la misma que si no existiera."""
    return get_object_or_404(Trabajo.objects.de(request.user), pk=pk)


def _resultado(documento) -> dict | None:
    datos = documento.abrir(Contenido.Tipo.RESULTADO)
    return json.loads(datos) if datos else None


def _partes(resultado: dict | None) -> list[tuple[str, bool]] | None:
    """Trozos del texto, con una marca en los que sustituyen a un dato."""
    if not resultado:
        return None
    texto, partes, fin = resultado["texto"], [], 0
    for a, b, _infotipo in resultado["tramos"]:
        partes += [(texto[fin:a], False), (texto[a:b], True)]
        fin = b
    return [p for p in [*partes, (texto[fin:], False)] if p[0]]


def _recuento(documentos, nombres: dict[str, str]) -> list[tuple[str, int]]:
    total = Counter()
    for d in documentos:
        total.update(d.resumen)
    return [
        (nombres.get(infotipo) or NOMBRES.get(infotipo, infotipo), n) for infotipo, n in total.most_common()
    ]


@usuario
@require_safe
def descargar_texto(request, pk):
    t = propio(request, pk)
    resultado = _resultado(get_object_or_404(t.documentos, trabajo__tipo=Trabajo.Tipo.TEXTO))
    if not resultado:
        raise Http404
    if request.method == "GET":
        registrar(Operacion.DESCARGAR_RESULTADO, request=request, trabajo=t.pk, tipo=t.tipo)
    cabeceras = {"Content-Disposition": f'attachment; filename="resultado-{str(pk)[:8]}.txt"'}
    return HttpResponse(resultado["texto"], content_type="text/plain; charset=utf-8", headers=cabeceras)


@usuario
@require_safe
def descargar_documento(request, pk, orden):
    t = propio(request, pk)
    d = get_object_or_404(t.documentos, orden=orden, estado=Documento.Estado.TERMINADO)
    pdf = d.abrir(Contenido.Tipo.RESULTADO)
    if pdf is None:
        raise Http404
    if request.method == "GET":
        registrar(Operacion.DESCARGAR_RESULTADO, request=request, trabajo=t.pk, tipo=t.tipo, orden=d.orden)
    formato = FORMATOS[d.formato]
    nombre = nombre_de_salida(d.orden, t.configuracion.get("procedimiento", ""), formato.extension)
    cabeceras = {
        "Content-Disposition": f'attachment; filename="{nombre}"',
        "X-Content-Type-Options": "nosniff",
    }
    return HttpResponse(pdf, content_type=formato.tipo, headers=cabeceras)


FILTROS_ESTADO = {
    "activos": (gettext_lazy("En espera o en proceso"), Trabajo.EN_CURSO),
    "revision": (gettext_lazy("Pendientes de revisión"), (Trabajo.Estado.REVISION,)),
    "terminados": (gettext_lazy("Terminados"), (Trabajo.Estado.TERMINADO,)),
    "errores": (
        gettext_lazy("Con errores"),
        (Trabajo.Estado.PARCIAL, Trabajo.Estado.FALLIDO, Trabajo.Estado.RECHAZADO),
    ),
    "borradores": (gettext_lazy("Sin enviar"), (Trabajo.Estado.BORRADOR,)),
    "cancelados": (gettext_lazy("Cancelados"), (Trabajo.Estado.CANCELADO,)),
    "caducados": (gettext_lazy("Caducados"), (Trabajo.Estado.CADUCADO,)),
}


@usuario
@require_safe
def mi_consumo(request):
    return render(request, "trabajos/consumo.html", {"filas": consumo.resumen(request.user)})


@usuario
@require_safe
def mis_trabajos(request):
    trabajos = Trabajo.objects.de(request.user).prefetch_related("documentos").order_by("-creado")
    estado, tipo = request.GET.get("estado", ""), request.GET.get("tipo", "")
    if estado in FILTROS_ESTADO:
        trabajos = trabajos.filter(estado__in=FILTROS_ESTADO[estado][1])
    if tipo in Trabajo.Tipo.values:
        trabajos = trabajos.filter(tipo=tipo)
    listado = Tabla(
        request,
        trabajos.annotate(n_documentos=Count("documentos")),
        [
            Columna(_("Trabajo"), "creado"),
            Columna(_("Estado"), "estado"),
            Columna(_("Documentos"), "n_documentos", numero=True, clave="documentos"),
            Columna(_("Se borra"), "caduca"),
        ],
        "-creado",
    )
    pagina = listado.pagina
    contexto = {
        "tabla": listado,
        "pagina": pagina,
        "estados": [(k, v[0]) for k, v in FILTROS_ESTADO.items()],
        "tipos": Trabajo.Tipo.choices,
        "estado": estado,
        "tipo": tipo,
        "activos": any(t.activo for t in pagina),
        "sondeo": sondeo(request, [(t.pk, t.estado, t.progreso) for t in pagina]),
        "nuevos": [(t, avisos.resultado(t)) for t in avisos.sin_ver(request.user)[:5]],
    }
    return render(request, "trabajos/lista.html", contexto)


@usuario
@require_safe
def descargar_zip(request, pk):
    t = propio(request, pk)
    if t.tipo != Trabajo.Tipo.LOTE or t.activo or not t.documentos.filter(estado=Documento.Estado.TERMINADO):
        raise Http404
    n = t.documentos.filter(estado=Documento.Estado.TERMINADO).count()
    if request.method == "GET":
        registrar(Operacion.DESCARGAR_RESULTADO, request=request, trabajo=t.pk, tipo=t.tipo, documentos=n)
    nombres = {c: i["nombre"] for c, i in t.abrir_privado().get("infotipos", {}).items()}
    sufijo = "pseudonimizado" if t.configuracion.get("procedimiento") == "pseudonimizar" else "anonimizado"
    cabeceras = {"Content-Disposition": f'attachment; filename="lote-{t.creado:%Y%m%d-%H%M}-{sufijo}.zip"'}
    return StreamingHttpResponse(
        empaquetado.generar(t, nombres), content_type="application/zip", headers=cabeceras
    )


LUGARES = {
    "texto": gettext_lazy("En el texto"),
    "páginas": gettext_lazy("En la imagen de las páginas, leída con OCR"),
    "imágenes": gettext_lazy("En las imágenes, leídas con OCR"),
    "códigos": gettext_lazy("En un código QR o de barras"),
}


def _orden(lugar: str) -> int:
    return list(LUGARES).index(lugar) if lugar in LUGARES else len(LUGARES)


def _restantes(d: Documento, nombres: dict[str, str]) -> list[dict]:
    """Lo que la verificación encuentra en el resultado entregado, para que su propietario lo compruebe."""
    if d.estado != Documento.Estado.TERMINADO or "datos_restantes" not in d.avisos:
        return []
    otro = _("En el contenido interno del fichero")
    return [
        {
            "dato": r["dato"],
            "tipo": nombres.get(r["infotipo"]) or NOMBRES.get(r["infotipo"], r["infotipo"]),
            "donde": "; ".join(
                dict.fromkeys(str(LUGARES.get(lugar, otro)) for lugar in sorted(r["lugares"], key=_orden))
            ),
        }
        for r in json.loads(d.abrir(Contenido.Tipo.RESTANTES) or "[]")
    ]


@usuario
@require_safe
def detalle(request, pk):
    t = propio(request, pk)
    if t.estado in Trabajo.AVISAN and not t.visto:
        Trabajo.objects.filter(pk=t.pk).update(visto=True)
    # Solo quien puede descargar la tabla llega a saber que existe.
    tabla_hasta = None
    if request.user.has_perm(Permiso.DESCARGAR_CORRESPONDENCIAS):
        tabla_hasta = (
            Correspondencias.objects.vigentes().filter(trabajo=t).values_list("caduca", flat=True).first()
        )
    documentos = list(t.documentos.all())
    nombres = {c: i["nombre"] for c, i in t.abrir_privado().get("infotipos", {}).items()}
    for d in documentos:
        d.restantes = _restantes(d, nombres)
        # Al rechazar un fichero se conserva su nombre, para que su propietario sepa cuál es.
        if d.estado == Documento.Estado.RECHAZADO and (nombre := d.abrir(Contenido.Tipo.NOMBRE)):
            d.nombre = nombre.decode()
    contexto = {
        "trabajo": t,
        "documentos": documentos,
        "tabla_hasta": tabla_hasta,
        "datos": _recuento(documentos, nombres),
        "con_restantes": any(d.restantes for d in documentos),
        "antivirus": antivirus.activo(),
        "sondeo": sondeo(request, (t.estado, [(d.estado, d.progreso) for d in documentos])),
    }
    asistente = ASISTENTES.get(t.tipo)
    if t.estado == Trabajo.Estado.BORRADOR:
        return redirect(t.tipo, t.pk, asistente.pasos[0].clave)
    if asistente:
        titulos = [p.titulo for p in asistente.pasos] + [asistente.resultado]
        contexto["pasos"] = estados(titulos, len(titulos) - 1)
    if t.estado == Trabajo.Estado.CADUCADO:  # ya no queda nada que mostrar ni descargar
        contexto["documentos"] = []
    elif t.tipo == Trabajo.Tipo.TEXTO:
        contexto["resultado"] = _partes(_resultado(documentos[0])) if documentos else None
    elif t.tipo == Trabajo.Tipo.DOCUMENTO:
        contexto["pdf"] = next((d for d in documentos if d.estado == Documento.Estado.TERMINADO), None)
    else:
        contexto["lote"] = True
        contexto["fallidos"] = [d.orden for d in documentos if d.estado == Documento.Estado.FALLIDO]
        contexto["terminados"] = sum(d.estado == Documento.Estado.TERMINADO for d in documentos)
    return render(request, "trabajos/detalle.html", contexto)


def _en_revision(request, pk) -> tuple[Trabajo, Documento, dict]:
    t = propio(request, pk)
    documento = t.documentos.filter(estado=Documento.Estado.REVISION).first()
    d = revision.detecciones(documento) if t.estado == Trabajo.Estado.REVISION and documento else None
    if d is None:
        raise Http404
    return t, documento, d


@usuario
@require_http_methods(["GET", "HEAD", "POST"])
def revisar(request, pk):
    """Revisión de lo detectado: qué se oculta y de qué tipo es, antes de generar el resultado. También se
    pueden añadir datos que no se han detectado y, en un documento, dibujar zonas que hay que eliminar.

    Nada se guarda hasta «Confirmar»: lo añadido viaja en el formulario, y «Vista previa», «Añadir»,
    «Deshacer» y «Rehacer» solo vuelven a mostrar la página.
    """
    t, documento, d = _en_revision(request, pk)
    if not t.visto:
        Trabajo.objects.filter(pk=t.pk).update(visto=True)
    propios = {c: i["nombre"] for c, i in t.abrir_privado().get("infotipos", {}).items()}
    nombres = {h["infotipo"]: NOMBRES.get(h["infotipo"], h["infotipo"]) for h in d["hallazgos"]} | propios
    datos = request.POST
    anadidos = revision.leer_anadidos(datos.get("anadidos"), d, nombres)
    deshechos = revision.leer_anadidos(datos.get("deshechos"), d, nombres)
    accion = datos.get("accion", "")
    antes = (len(anadidos), len(deshechos))
    if accion == "anadir_termino":
        texto, infotipo = datos.get("nuevo-texto", "").strip(), datos.get("nuevo-infotipo")
        if not texto or len(texto) > revision.MAXIMO_TERMINO or infotipo not in nombres:
            messages.error(
                request,
                _("Escribe el dato, de %(n)s caracteres como mucho, y elige su tipo.")
                % {"n": revision.MAXIMO_TERMINO},
            )
        elif not revision.buscar(d["texto"], texto):
            messages.error(request, _("Ese texto no aparece en el documento como palabras completas."))
        elif len(anadidos) < revision.MAXIMO_ANADIDOS:
            anadidos, deshechos = [*anadidos, {"tipo": "termino", "texto": texto, "infotipo": infotipo}], []
    elif accion == "anadir_aparicion":  # lo seleccionado en la vista previa, solo ahí (#171)
        try:
            inicio, fin = int(datos.get("nuevo-inicio", "")), int(datos.get("nuevo-fin", ""))
        except ValueError:
            inicio = fin = None
        tramo = revision.aparicion_valida(d["texto"], inicio, fin)
        infotipo = datos.get("nuevo-infotipo")
        if not tramo or infotipo not in nombres:
            messages.error(
                request,
                _("Selecciona el dato, de %(n)s caracteres como mucho, y elige su tipo.")
                % {"n": revision.MAXIMO_TERMINO},
            )
        elif len(anadidos) < revision.MAXIMO_ANADIDOS:
            elemento = {"tipo": "aparicion", "inicio": tramo[0], "fin": tramo[1], "infotipo": infotipo}
            anadidos, deshechos = [*anadidos, elemento], []
    elif accion == "anadir_zona":
        if zona := revision.zona_en_porcentaje(datos, d):
            if len(anadidos) < revision.MAXIMO_ANADIDOS:
                anadidos, deshechos = [*anadidos, zona], []
        else:
            messages.error(request, _("Indica una página que exista y la zona en porcentajes, de 0 a 100."))
    elif accion == "deshacer" and anadidos:
        anadidos, deshechos = anadidos[:-1], [*deshechos, anadidos[-1]]
    elif accion == "rehacer" and deshechos:
        anadidos, deshechos = [*anadidos, deshechos[-1]], deshechos[:-1]
    # Lo que se anuncia al lector de pantalla cuando la página cambia sin recargarse.
    cambiado = (len(anadidos), len(deshechos)) != antes
    anuncio = (
        {
            "anadir_termino": _("Dato añadido."),
            "anadir_aparicion": _("Dato añadido."),
            "anadir_zona": _("Zona añadida."),
            "deshacer": _("Deshecho lo último."),
            "rehacer": _("Rehecho."),
        }.get(accion)
        if cambiado
        else _("Vista previa actualizada.")
        if accion == "previa"
        else ""
    )
    completo = revision.con_anadidos(d, anadidos)
    lista = revision.leer_decisiones(revision.grupos(completo), datos, nombres)
    graficos = revision.leer_graficos(revision.graficos(d), datos)
    if accion == "confirmar" and request.method == "POST":
        guardado, cuentas = revision.decision(completo, lista, anadidos, graficos)
        if revision.confirmar(documento, guardado):
            registrar(Operacion.REVISAR_TRABAJO, request=request, trabajo=t.pk, tipo=t.tipo, **cuentas)
            if valores := revision.excepciones(lista):
                _guardar_excepciones(request, valores)
            messages.success(request, _("Se ha guardado la revisión: el resultado se está generando."))
        else:
            messages.info(request, _("El trabajo ya no está pendiente de revisión."))
        return redirect("trabajo", t.pk)
    paginas = (
        revision.zonas(completo, lista, nombres, anadidos, graficos) if "extraido" in d["extra"] else None
    )
    tipos = Counter(g.nuevo_infotipo for g in lista)
    contexto = {
        "trabajo": t,
        "grupos": lista,
        "tipos": sorted(((c, nombres.get(c, c), n) for c, n in tipos.items()), key=lambda t: t[1]),
        # Lo que se acaba de usar sigue a la vista, también sin JavaScript.
        "abierta": {"anadir_termino": "anadir", "anadir_zona": "zona"}.get(accion, ""),
        "graficos": [(g, NOMBRES_GRAFICOS.get(g.clase, g.clase)) for g in graficos],
        "nombres": sorted(nombres.items(), key=lambda n: n[1]),
        "partes": revision.partes(completo, lista, nombres),
        "paginas": paginas,
        "anadidos": [
            (
                e | ({"texto": d["texto"][e["inicio"] : e["fin"]]} if e["tipo"] == "aparicion" else {}),
                nombres.get(e.get("infotipo"), ""),
            )
            for e in anadidos
        ],
        "anadidos_json": json.dumps(anadidos, ensure_ascii=False),
        "deshechos_json": json.dumps(deshechos, ensure_ascii=False),
        "deshechos": len(deshechos),
        "previa": request.method == "POST",
        "anuncio": anuncio,
    }
    return render(request, "trabajos/revisar.html", contexto)


DESCARTADOS = gettext_lazy("Descartados al revisar")


def _guardar_excepciones(request, valores: list[str]) -> None:
    """Añade los valores a la lista de excepciones personal «Descartados al revisar», que se crea si no existe."""
    nombre = str(DESCARTADOS)
    with transaction.atomic():
        lista = (
            ListaExcepciones.objects.select_for_update()
            .filter(propietario=request.user, nombre=nombre)
            .first()
        )
        nueva = lista is None
        lista = lista or ListaExcepciones(propietario=request.user, nombre=nombre)
        definicion = {"completa": True, "mayusculas": False, "tildes": False, "infotipos": []} | lista.abrir()
        definicion["terminos"] = list(dict.fromkeys([*definicion.get("terminos", []), *valores]))
        lista.poner(definicion)
        lista.save()
        registrar(
            Operacion.CREAR_LISTA if nueva else Operacion.CAMBIAR_LISTA,
            request=request,
            motivo="personal",
            registros=len(valores),
        )
    messages.info(
        request,
        _("Los datos que no se ocultan se han guardado en tu lista de excepciones «%(lista)s».")
        % {"lista": nombre},
    )


@usuario
@require_safe
def palabras_revision(request, pk, numero):
    """Las palabras de una página del documento pendiente de revisión y dónde están, para seleccionar texto
    sobre su imagen (#171)."""
    _t, _documento, d = _en_revision(request, pk)
    if "extraido" not in d["extra"] or not 0 <= numero < len(d["extra"]["extraido"]["paginas"]):
        raise Http404
    respuesta = JsonResponse({"palabras": revision.palabras(d, numero)})
    respuesta["Cache-Control"] = "private, no-store"
    return respuesta


@usuario
@require_safe
def pagina_revision(request, pk, numero):
    """Imagen de una página del documento pendiente de revisión, hecha en el servidor desde el original."""
    t, documento, d = _en_revision(request, pk)
    if "extraido" not in d["extra"] or not 0 <= numero < len(d["extra"]["extraido"]["paginas"]):
        raise Http404
    proceso = t.configuracion["proceso"]
    try:
        _info, png = ejecutar(
            "motor.vista:pagina",
            documento.abrir(Contenido.Tipo.ORIGINAL),
            memoria_mb=proceso["memoria"],
            segundos=proceso["tiempo"],
            numero=numero,
            imagen=FORMATOS[documento.formato].clase == "imagen",
        )
    except Limite:
        raise Http404 from None
    respuesta = HttpResponse(png, content_type="image/png")
    respuesta["Cache-Control"] = "private, no-store"
    return respuesta


@usuario
@require_http_methods(["GET", "HEAD", "POST"])
def repetir(request, pk):
    """Nuevo lote con la configuración de otro, para volver a subir los documentos que fallaron.

    Los originales se borran siempre al terminar: hay que elegirlos de nuevo.
    """
    t = propio(request, pk)
    fallidos = list(t.documentos.filter(estado=Documento.Estado.FALLIDO).values_list("orden", flat=True))
    if t.tipo != Trabajo.Tipo.LOTE or t.activo or not fallidos or t.privado is None:
        raise Http404
    form = Ficheros(request.POST or None, request.FILES or None, request=request, maximo=len(fallidos))
    if request.method == "POST" and form.is_valid():
        try:
            nuevo = repetir_lote(t, form.cleaned_data["ficheros"], request)
        except consumo.LimiteSuperado as e:
            limites_superados(request, e.superados, bloqueo=True, trabajo=None)
            return redirect("repetir", t.pk)
        return redirect("trabajo", nuevo.pk)
    return render(request, "trabajos/repetir.html", {"trabajo": t, "fallidos": fallidos, "form": form})


@usuario
@require_POST
def cancelar(request, pk):
    t = propio(request, pk)
    if t.cancelar():
        registrar(Operacion.CANCELAR_TRABAJO, request=request, trabajo=t.pk, tipo=t.tipo)
        messages.success(request, _("El trabajo se ha cancelado y su contenido se ha borrado."))
    else:
        messages.info(request, _("El trabajo ya había terminado."))
    return redirect("trabajo", t.pk)


# El permiso se comprueba antes de buscar el trabajo: sin él, la respuesta no depende de si hay algo.
con_correspondencias = permission_required(Permiso.DESCARGAR_CORRESPONDENCIAS, raise_exception=True)


def _tabla(request, pk) -> Correspondencias:
    return get_object_or_404(
        Correspondencias.objects.vigentes().filter(trabajo__in=Trabajo.objects.de(request.user)), pk=pk
    )


@con_correspondencias
@require_safe
def correspondencias(request, pk):
    c = _tabla(request, pk)
    datos = tabla.csv(c)
    if request.method == "GET":
        registrar(Operacion.DESCARGAR_CORRESPONDENCIAS, request=request, trabajo=pk)
    nombre = f"correspondencias-{str(pk)[:8]}.csv"
    cabeceras = {"Content-Disposition": f'attachment; filename="{nombre}"'}
    return HttpResponse(datos, content_type="text/csv; charset=utf-8", headers=cabeceras)


@con_correspondencias
@require_http_methods(["GET", "HEAD", "POST"])
def borrar_correspondencias(request, pk):
    c = _tabla(request, pk)
    if request.method != "POST":
        return render(request, "trabajos/borrar_correspondencias.html", {"trabajo": c.trabajo})
    c.delete()
    registrar(Operacion.BORRAR_CORRESPONDENCIAS, request=request, trabajo=pk)
    messages.success(request, _("La tabla de correspondencias se ha borrado."))
    return redirect("trabajo", pk)


@usuario
@require_http_methods(["GET", "HEAD", "POST"])
def borrar(request, pk):
    """Borra el trabajo con su resultado y su tabla de correspondencias. Si está en proceso, hay que cancelarlo."""
    t = propio(request, pk)
    if t.activo:
        messages.info(request, _("Cancela el trabajo antes de borrarlo."))
        return redirect("trabajo", pk)
    if request.method != "POST":
        return render(request, "trabajos/borrar.html", {"trabajo": t})
    tipo = t.tipo
    with transaction.atomic():
        t.anular_reservas()
        t.delete()
    registrar(Operacion.BORRAR_TRABAJO, request=request, trabajo=pk, tipo=tipo)
    messages.success(request, _("El trabajo se ha borrado."))
    return redirect("mis_trabajos")
