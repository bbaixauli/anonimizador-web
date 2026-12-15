"""Revisión de las detecciones antes de generar el resultado.

Si el trabajo la pide, el documento se procesa en dos veces. La primera lee el documento y detecta los datos:
guarda lo detectado, cifrado, y el documento queda pendiente de revisión con su original. Su propietario decide
qué se oculta y de qué tipo es (`aplicar`). La segunda vez se genera el resultado con esas decisiones, sin
volver a leer ni a detectar: solo se repiten los pasos que no dependen de ello.

Lo descartado no se busca en la verificación: es una decisión de la persona, no un fallo.
"""

import json
from dataclasses import dataclass, field

from motor.analisis import Hallazgo

from .models import Contenido, Documento
from .procesadores import Salida


@dataclass
class Revisado:
    texto: str
    hallazgos: list[Hallazgo]
    avisos: list[str]
    uso: dict
    descartados: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)


def pide_revision(documento: Documento) -> bool:
    return (
        bool(documento.trabajo.configuracion.get("revisar"))
        and not documento.contenidos.filter(tipo=Contenido.Tipo.REVISION).exists()
    )


def pendiente(documento: Documento, *, texto: str, hallazgos, avisos, uso: dict, **extra) -> Salida:
    """La salida de la primera vez: lo detectado, que se guarda para la revisión."""
    detecciones = {
        "texto": texto,
        "hallazgos": [h.como_dict() for h in hallazgos],
        "avisos": list(avisos),
        "uso": uso,
        "extra": extra,
    }
    resumen = {}
    for h in hallazgos:
        resumen[h.infotipo] = resumen.get(h.infotipo, 0) + 1
    return Salida({Contenido.Tipo.DETECCIONES: detecciones}, resumen, list(avisos), {}, pendiente=True)


def detecciones(documento: Documento) -> dict | None:
    datos = documento.abrir(Contenido.Tipo.DETECCIONES)
    return json.loads(datos) if datos else None


def revisado(documento: Documento) -> Revisado | None:
    """Lo detectado con las decisiones de la revisión, si ya se ha revisado."""
    decision = documento.abrir(Contenido.Tipo.REVISION)
    if decision is None:
        return None
    d, decision = detecciones(documento), json.loads(decision)
    return Revisado(
        texto=d["texto"],
        hallazgos=[Hallazgo(**h) for h in decision["hallazgos"]],
        avisos=d["avisos"],
        uso=d["uso"],
        descartados=decision["descartados"],
        extra=d["extra"],
    )


# Decisiones de la revisión. Las detecciones se agrupan por tipo y valor: lo habitual es decidir una vez por dato,
# no por cada vez que aparece. «elegir» permite decidir aparición por aparición.
TODAS, ELEGIR, NINGUNA = "todas", "elegir", "ninguna"
CONTEXTO = 40  # caracteres a cada lado de una aparición


@dataclass
class Aparicion:
    indice: int  # en la lista de detecciones
    antes: str
    valor: str
    despues: str
    pagina: int | None = None


@dataclass
class Grupo:
    clave: int
    infotipo: str
    valor: str
    apariciones: list[Aparicion]
    decision: str = TODAS
    nuevo_infotipo: str = ""
    elegidas: set[int] = field(default_factory=set)

    def aplica(self, i: int) -> bool:
        return self.decision == TODAS or (self.decision == ELEGIR and i in self.elegidas)


def _normalizar(valor: str) -> str:
    return " ".join(valor.split()).casefold()


def grupos(d: dict) -> list[Grupo]:
    texto = d["texto"]
    posiciones = d["extra"].get("extraido", {}).get("posiciones")

    def pagina(h) -> int | None:
        return next((p[0] for p in posiciones[h["inicio"] : h["fin"]] if p), None) if posiciones else None

    porclave: dict[tuple[str, str], Grupo] = {}
    for i, h in enumerate(d["hallazgos"]):
        valor = texto[h["inicio"] : h["fin"]]
        g = porclave.setdefault(
            (h["infotipo"], _normalizar(valor)), Grupo(len(porclave), h["infotipo"], valor, [])
        )
        g.apariciones.append(
            Aparicion(
                i,
                texto[max(0, h["inicio"] - CONTEXTO) : h["inicio"]],
                valor,
                texto[h["fin"] : h["fin"] + CONTEXTO],
                pagina(h),
            )
        )
    for g in porclave.values():
        g.nuevo_infotipo, g.elegidas = g.infotipo, {a.indice for a in g.apariciones}
    return list(porclave.values())


def leer_decisiones(lista: list[Grupo], datos, infotipos) -> list[Grupo]:
    """Aplica a los grupos lo enviado en el formulario. Lo que no se entiende se deja como estaba: ocultar."""
    for g in lista:
        decision = datos.get(f"grupo-{g.clave}", TODAS)
        g.decision = decision if decision in (TODAS, ELEGIR, NINGUNA) else TODAS
        infotipo = datos.get(f"infotipo-{g.clave}", g.infotipo)
        g.nuevo_infotipo = infotipo if infotipo in infotipos else g.infotipo
        if g.decision == ELEGIR:
            g.elegidas = {a.indice for a in g.apariciones if datos.get(f"aparicion-{a.indice}")}
    return lista


def decision(d: dict, lista: list[Grupo]) -> tuple[dict, dict]:
    """Lo que se guarda para la segunda vez y los recuentos para la auditoría."""
    hallazgos, descartados = [], []
    aplicadas = descartadas = cambiadas = 0
    for g in lista:
        for a in g.apariciones:
            h = d["hallazgos"][a.indice]
            if not g.aplica(a.indice):
                descartadas += 1
                descartados.append(a.valor)
                continue
            aplicadas += 1
            if g.nuevo_infotipo != h["infotipo"]:
                cambiadas += 1
                h = h | {"infotipo": g.nuevo_infotipo}
            hallazgos.append(h)
    hallazgos.sort(key=lambda h: (h["inicio"], h["fin"]))
    guardado = {"hallazgos": hallazgos, "descartados": list(dict.fromkeys(descartados))}
    return guardado, {"aplicadas": aplicadas, "descartadas": descartadas, "cambiadas": cambiadas}


def partes(d: dict, lista: list[Grupo], nombres: dict[str, str]) -> list[tuple[str, str, str]]:
    """El texto en trozos `(texto, estado, etiqueta)`: estado «» si no es un dato, «oculta» o «queda»."""
    hallazgos = d["hallazgos"]
    marcas = sorted(
        (
            (hallazgos[a.indice]["inicio"], hallazgos[a.indice]["fin"], g, a.indice)
            for g in lista
            for a in g.apariciones
        ),
        key=lambda m: (m[0], m[1]),
    )
    texto, trozos, fin = d["texto"], [], 0
    for a, b, g, i in marcas:
        if a < fin:  # solapada con la anterior: se muestra la primera
            continue
        trozos.append((texto[fin:a], "", ""))
        nombre = nombres.get(g.nuevo_infotipo, g.nuevo_infotipo)
        trozos.append((texto[a:b], "oculta" if g.aplica(i) else "queda", nombre))
        fin = b
    trozos.append((texto[fin:], "", ""))
    return [t for t in trozos if t[0]]


def girar(caja, pagina: dict) -> tuple[float, float, float, float]:
    """De las coordenadas de la página sin girar, las de `motor.extraccion`, a las de la página como se ve."""
    x0, y0, x1, y1 = caja
    giro, ancho, alto = pagina["rotacion"] % 360, pagina["ancho"], pagina["alto"]
    if giro == 90:  # sin girar, la página mide `alto` × `ancho`
        return ancho - y1, x0, ancho - y0, x1
    if giro == 180:
        return ancho - x1, alto - y1, ancho - x0, alto - y0
    if giro == 270:
        return y0, alto - x1, y1, alto - x0
    return x0, y0, x1, y1


def zonas(d: dict, lista: list[Grupo], nombres: dict[str, str]) -> list[dict]:
    """Por cada página, su tamaño y los rectángulos de lo detectado, para dibujarlos sobre su imagen."""
    from motor.extraccion import Extraido

    extraido = Extraido(d["extra"]["extraido"])
    paginas = [{"numero": n, **p, "zonas": []} for n, p in enumerate(extraido.paginas)]
    for g in lista:
        for a in g.apariciones:
            h = d["hallazgos"][a.indice]
            for z in extraido.zonas(h["inicio"], h["fin"]):
                x0, y0, x1, y1 = girar(z.caja, paginas[z.pagina])
                paginas[z.pagina]["zonas"].append(
                    {
                        "x": round(x0, 2),
                        "y": round(y0, 2),
                        "ancho": round(x1 - x0, 2),
                        "alto": round(y1 - y0, 2),
                        "estado": "oculta" if g.aplica(a.indice) else "queda",
                        "nombre": nombres.get(g.nuevo_infotipo, g.nuevo_infotipo),
                    }
                )
    return paginas


def confirmar(documento: Documento, guardado: dict) -> bool:
    """Guarda lo decidido y vuelve a poner el documento en la cola para generar el resultado."""
    from django.db import transaction

    from .models import Trabajo
    from .tareas import encolar

    with transaction.atomic():
        if not Trabajo.objects.filter(pk=documento.trabajo_id, estado=Trabajo.Estado.REVISION).update(
            estado=Trabajo.Estado.EN_COLA, caduca=None
        ):
            return False
        Documento.objects.filter(pk=documento.pk).update(estado=Documento.Estado.EN_COLA, progreso=0)
        documento.guardar(Contenido.Tipo.REVISION, guardado)
        encolar(documento.pk)
    return True
