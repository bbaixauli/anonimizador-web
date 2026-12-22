"""Revisión de las detecciones antes de generar el resultado.

Si el trabajo la pide, el documento se procesa en dos veces. La primera lee el documento y detecta los datos:
guarda lo detectado, cifrado, y el documento queda pendiente de revisión con su original. Su propietario decide
qué se oculta y de qué tipo es (`aplicar`). La segunda vez se genera el resultado con esas decisiones, sin
volver a leer ni a detectar: solo se repiten los pasos que no dependen de ello.

Lo descartado no se busca en la verificación: es una decisión de la persona, no un fallo.
"""

import hashlib
import json
import re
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
    zonas: list[list] = field(default_factory=list)  # dibujadas: [página, x0, y0, x1, y1], sin girar
    graficos: int = 0  # firmas, logos y sellos que se ocultan, ya incluidos en `zonas`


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
        zonas=decision.get("zonas", []),
        graficos=decision.get("graficos", 0),
    )


# Decisiones de la revisión. Las detecciones se agrupan por tipo y valor: lo habitual es decidir una vez por dato,
# no por cada vez que aparece. «elegir» permite decidir aparición por aparición. Los campos del formulario se
# nombran por el grupo y por la posición de cada aparición, no por su orden: así siguen valiendo aunque se
# añadan datos entre una vista previa y la siguiente.
TODAS, ELEGIR, NINGUNA = "todas", "elegir", "ninguna"
CONTEXTO = 40  # caracteres a cada lado de una aparición
MAXIMO_TERMINO = 200
MAXIMO_ANADIDOS = 200
MAXIMO_APARICIONES = 1000  # de un término añadido


@dataclass
class Aparicion:
    h: dict  # la detección
    antes: str
    valor: str
    despues: str
    pagina: int | None = None

    @property
    def id(self) -> str:
        return f"{self.h['inicio']}-{self.h['fin']}"


@dataclass
class Grupo:
    clave: str
    infotipo: str
    valor: str
    apariciones: list[Aparicion]
    decision: str = TODAS
    nuevo_infotipo: str = ""
    elegidas: set[str] = field(default_factory=set)
    excepcion: bool = False  # guardar el valor como excepción, si no se oculta

    def aplica(self, a: Aparicion) -> bool:
        return self.decision == TODAS or (self.decision == ELEGIR and a.id in self.elegidas)

    @property
    def estado(self) -> str:
        """«oculta» si se oculta en todas sus apariciones, «queda» si en ninguna y, si no, «parte»."""
        ocultas = sum(map(self.aplica, self.apariciones))
        return "oculta" if ocultas == len(self.apariciones) else "queda" if not ocultas else "parte"

    @property
    def manual(self) -> bool:
        return all(a.h.get("origen") == "manual" for a in self.apariciones)


def _normalizar(valor: str) -> str:
    return " ".join(valor.split()).casefold()


def _clave(infotipo: str, valor: str) -> str:
    return hashlib.sha256(f"{infotipo}\0{_normalizar(valor)}".encode()).hexdigest()[:12]


def grupos(d: dict) -> list[Grupo]:
    texto = d["texto"]
    posiciones = d["extra"].get("extraido", {}).get("posiciones")

    def pagina(h) -> int | None:
        return next((p[0] for p in posiciones[h["inicio"] : h["fin"]] if p), None) if posiciones else None

    porclave: dict[str, Grupo] = {}
    for h in d["hallazgos"]:
        valor = texto[h["inicio"] : h["fin"]]
        clave = _clave(h["infotipo"], valor)
        g = porclave.setdefault(clave, Grupo(clave, h["infotipo"], valor, []))
        g.apariciones.append(
            Aparicion(
                h,
                texto[max(0, h["inicio"] - CONTEXTO) : h["inicio"]],
                valor,
                texto[h["fin"] : h["fin"] + CONTEXTO],
                pagina(h),
            )
        )
    for g in porclave.values():
        g.nuevo_infotipo, g.elegidas = g.infotipo, {a.id for a in g.apariciones}
    return list(porclave.values())


def leer_decisiones(lista: list[Grupo], datos, infotipos) -> list[Grupo]:
    """Aplica a los grupos lo enviado en el formulario. Lo que no se entiende se deja como estaba: ocultar.

    Una aparición que no estaba en el formulario, porque llega con un dato añadido, se oculta."""
    for g in lista:
        decision = datos.get(f"grupo-{g.clave}", TODAS)
        g.decision = decision if decision in (TODAS, ELEGIR, NINGUNA) else TODAS
        infotipo = datos.get(f"infotipo-{g.clave}", g.infotipo)
        g.nuevo_infotipo = infotipo if infotipo in infotipos else g.infotipo
        g.excepcion = g.decision == NINGUNA and bool(datos.get(f"excepcion-{g.clave}"))
        if g.decision == ELEGIR:
            g.elegidas = {
                a.id
                for a in g.apariciones
                if datos.get(f"aparicion-{a.id}") or not datos.get(f"presente-{a.id}")
            }
    return lista


# --- Datos y zonas añadidos a mano (#39)
#
# Mientras se revisa, lo añadido viaja en el formulario, en orden, para poder deshacerlo y rehacerlo sin guardar
# nada. Cada elemento es `{"tipo": "termino", "texto": ..., "infotipo": ...}`, que se oculta en todas sus
# apariciones; `{"tipo": "aparicion", "inicio": a, "fin": b, "infotipo": ...}`, solo ese tramo del texto (#171),
# o `{"tipo": "zona", "pagina": n, "caja": [x0, y0, x1, y1]}`, con la caja en puntos de la página como se ve.


def buscar(texto: str, termino: str) -> list[tuple[int, int]]:
    """Las apariciones del término como palabras completas, sin distinguir mayúsculas ni espacios."""
    palabras = termino.split()
    if not palabras:
        return []
    patron = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, palabras)) + r"(?!\w)", re.IGNORECASE)
    return [m.span() for m in patron.finditer(texto)][:MAXIMO_APARICIONES]


def leer_anadidos(valor: str, d: dict, infotipos) -> list[dict]:
    """Lo añadido que llega en el formulario. Lo que no es válido se descarta."""
    try:
        elementos = json.loads(valor or "[]")
    except ValueError:
        return []
    paginas = d["extra"].get("extraido", {}).get("paginas", [])
    salida = []
    for e in elementos[:MAXIMO_ANADIDOS] if isinstance(elementos, list) else []:
        if not isinstance(e, dict):
            continue
        if e.get("tipo") == "termino":
            texto, infotipo = e.get("texto"), e.get("infotipo")
            if isinstance(texto, str) and 0 < len(texto.strip()) <= MAXIMO_TERMINO and infotipo in infotipos:
                salida.append({"tipo": "termino", "texto": texto.strip(), "infotipo": infotipo})
        elif e.get("tipo") == "aparicion" and (
            tramo := aparicion_valida(d["texto"], e.get("inicio"), e.get("fin"))
        ):
            if e.get("infotipo") in infotipos:
                a, b = tramo
                salida.append({"tipo": "aparicion", "inicio": a, "fin": b, "infotipo": e["infotipo"]})
        elif e.get("tipo") == "zona" and (caja := _caja_valida(e.get("pagina"), e.get("caja"), paginas)):
            salida.append({"tipo": "zona", "pagina": e["pagina"], "caja": caja})
    return salida


def _entero(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def aparicion_valida(texto: str, inicio, fin) -> tuple[int, int] | None:
    """El tramo de una aparición añadida, sin los espacios de los extremos, si es válido."""
    if not (_entero(inicio) and _entero(fin) and 0 <= inicio < fin <= len(texto)):
        return None
    tramo = texto[inicio:fin]
    inicio, fin = inicio + len(tramo) - len(tramo.lstrip()), fin - len(tramo) + len(tramo.rstrip())
    return (inicio, fin) if 0 < fin - inicio <= MAXIMO_TERMINO else None


def _caja_valida(pagina, caja, paginas: list[dict]) -> list[float] | None:
    if not isinstance(pagina, int) or isinstance(pagina, bool) or not 0 <= pagina < len(paginas):
        return None
    if not isinstance(caja, list) or len(caja) != 4:
        return None
    if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in caja):
        return None
    p = paginas[pagina]
    x0, y0 = max(0.0, float(caja[0])), max(0.0, float(caja[1]))
    x1, y1 = min(float(p["ancho"]), float(caja[2])), min(float(p["alto"]), float(caja[3]))
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]


def zona_en_porcentaje(datos, d: dict) -> dict | None:
    """La zona del formulario, en porcentajes de la página (la alternativa con teclado a dibujarla)."""
    paginas = d["extra"].get("extraido", {}).get("paginas", [])
    try:
        n = int(datos.get("zona-pagina", "")) - 1
        x, y, ancho, alto = (
            float(datos.get(f"zona-{k}", "").replace(",", ".")) for k in ("x", "y", "ancho", "alto")
        )
    except ValueError:
        return None
    if not 0 <= n < len(paginas) or not all(0 <= v <= 100 for v in (x, y, ancho, alto)):
        return None
    p = paginas[n]
    caja = [
        x * p["ancho"] / 100,
        y * p["alto"] / 100,
        (x + ancho) * p["ancho"] / 100,
        (y + alto) * p["alto"] / 100,
    ]
    caja = _caja_valida(n, caja, paginas)
    return {"tipo": "zona", "pagina": n, "caja": caja} if caja else None


def con_anadidos(d: dict, anadidos: list[dict]) -> dict:
    """Las detecciones con los términos añadidos. Un término añadido sustituye a lo detectado que se le solapa:
    el resultado ocupa los dos, con el tipo elegido a mano."""
    hallazgos = [dict(h) for h in d["hallazgos"]]
    for e in anadidos:
        if e["tipo"] == "termino":
            tramos, valor = buscar(d["texto"], e["texto"]), e["texto"]
        elif e["tipo"] == "aparicion":
            tramos, valor = [(e["inicio"], e["fin"])], d["texto"][e["inicio"] : e["fin"]]
        else:
            continue
        for a, b in tramos:
            solapados = [h for h in hallazgos if h["inicio"] < b and a < h["fin"]]
            if any(h["inicio"] <= a and b <= h["fin"] and h.get("origen") == "manual" for h in solapados):
                continue  # ya lo cubre otro término añadido
            for h in solapados:
                hallazgos.remove(h)
                a, b = min(a, h["inicio"]), max(b, h["fin"])
            hallazgos.append(
                {
                    "inicio": a,
                    "fin": b,
                    "infotipo": e["infotipo"],
                    "entidad": f"manual:{_normalizar(valor)}",
                    "confianza": 1.0,
                    "origen": "manual",
                }
            )
    hallazgos.sort(key=lambda h: (h["inicio"], h["fin"]))
    return d | {"hallazgos": hallazgos}


# --- Firmas, logos y sellos detectados (#170)
#
# Se proponen marcados: el propietario desmarca los que no hay que ocultar. Como en las apariciones, cada casilla
# va con un campo oculto que dice que estaba en el formulario: si no llega, se oculta.


@dataclass
class Grafico:
    indice: int
    clase: str
    pagina: int
    caja: list[float]  # en la página sin girar
    oculta: bool = True
    en: str = "pagina"  # o «imagen», en un documento de Office: `pagina` es entonces el número de la imagen


def graficos(d: dict) -> list[Grafico]:
    return [
        Grafico(i, g["clase"], g["pagina"], g["caja"], en=g.get("en", "pagina"))
        for i, g in enumerate(d["extra"].get("graficos", []))
    ]


def leer_graficos(lista: list[Grafico], datos) -> list[Grafico]:
    for g in lista:
        g.oculta = bool(datos.get(f"grafico-{g.indice}")) or not datos.get(f"grafico-presente-{g.indice}")
    return lista


def decision(d: dict, lista: list[Grupo], anadidos=(), graficos_=()) -> tuple[dict, dict]:
    """Lo que se guarda para la segunda vez y los recuentos para la auditoría."""
    hallazgos, descartados = [], []
    aplicadas = descartadas = cambiadas = anadidas = 0
    for g in lista:
        for a in g.apariciones:
            h = a.h
            if not g.aplica(a):
                descartadas += 1
                descartados.append(a.valor)
                continue
            aplicadas += 1
            anadidas += h.get("origen") == "manual"
            if g.nuevo_infotipo != h["infotipo"]:
                cambiadas += 1
                h = h | {"infotipo": g.nuevo_infotipo}
            hallazgos.append(h)
    hallazgos.sort(key=lambda h: (h["inicio"], h["fin"]))
    paginas = d["extra"].get("extraido", {}).get("paginas", [])
    zonas_ = [
        [e["pagina"], *desgirar(e["caja"], paginas[e["pagina"]])] for e in anadidos if e["tipo"] == "zona"
    ]
    dibujadas = len(zonas_)
    ocultos = [g for g in graficos_ if g.oculta]
    zonas_ += [[g.pagina, *g.caja] for g in ocultos]
    guardado = {
        "hallazgos": hallazgos,
        "descartados": list(dict.fromkeys(descartados)),
        "zonas": zonas_,
        "graficos": len(ocultos),
    }
    cuentas = {"aplicadas": aplicadas, "descartadas": descartadas, "cambiadas": cambiadas}
    cuentas |= {"anadidas": anadidas, "dibujadas": dibujadas}
    if graficos_:
        cuentas |= {"graficos_ocultos": len(ocultos), "graficos_dejados": len(graficos_) - len(ocultos)}
    return guardado, cuentas


def excepciones(lista: list[Grupo]) -> list[str]:
    """Los valores descartados que se guardan como excepción."""
    return list(dict.fromkeys(g.valor for g in lista if g.excepcion))


@dataclass
class Parte:
    """Un trozo del texto de la vista previa. Si es un dato, `estado` es «oculta» o «queda» y lleva su grupo y
    su aparición, para enlazarlo con la lista de datos."""

    texto: str
    estado: str = ""
    nombre: str = ""
    clave: str = ""
    aparicion: str = ""


def partes(d: dict, lista: list[Grupo], nombres: dict[str, str]) -> list[Parte]:
    """El texto en trozos, los datos aparte."""
    marcas = sorted(
        ((a.h["inicio"], a.h["fin"], g, a) for g in lista for a in g.apariciones), key=lambda m: m[:2]
    )
    texto, trozos, fin = d["texto"], [], 0
    for inicio, final, g, a in marcas:
        if inicio < fin:  # solapada con la anterior: se muestra la primera
            continue
        trozos.append(Parte(texto[fin:inicio]))
        nombre = nombres.get(g.nuevo_infotipo, g.nuevo_infotipo)
        estado = "oculta" if g.aplica(a) else "queda"
        trozos.append(Parte(texto[inicio:final], estado, nombre, g.clave, a.id))
        fin = final
    trozos.append(Parte(texto[fin:]))
    return [t for t in trozos if t.texto]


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


def desgirar(caja, pagina: dict) -> tuple[float, float, float, float]:
    """Lo contrario de `girar`: de la página como se ve a la página sin girar."""
    x0, y0, x1, y1 = caja
    giro, ancho, alto = pagina["rotacion"] % 360, pagina["ancho"], pagina["alto"]
    if giro == 90:
        return y0, ancho - x1, y1, ancho - x0
    if giro == 180:
        return ancho - x1, alto - y1, ancho - x0, alto - y0
    if giro == 270:
        return alto - y1, x0, alto - y0, x1
    return x0, y0, x1, y1


def _rectangulo(caja, **extra) -> dict:
    x0, y0, x1, y1 = caja
    return {
        "x": round(x0, 2),
        "y": round(y0, 2),
        "ancho": round(x1 - x0, 2),
        "alto": round(y1 - y0, 2),
    } | extra


def zonas(d: dict, lista: list[Grupo], nombres: dict[str, str], anadidos=(), graficos_=()) -> list[dict]:
    """Por cada página, su tamaño y los rectángulos de lo detectado y de lo dibujado, para verlos sobre su
    imagen, en las coordenadas de la página como se ve."""
    from motor.extraccion import Extraido

    from .graficos import NOMBRES

    extraido = Extraido(d["extra"]["extraido"])
    paginas = [{"numero": n, **p, "zonas": []} for n, p in enumerate(extraido.paginas)]
    for g in lista:
        for a in g.apariciones:
            for z in extraido.zonas(a.h["inicio"], a.h["fin"]):
                paginas[z.pagina]["zonas"].append(
                    _rectangulo(
                        girar(z.caja, paginas[z.pagina]),
                        estado="oculta" if g.aplica(a) else "queda",
                        nombre=nombres.get(g.nuevo_infotipo, g.nuevo_infotipo),
                        clave=g.clave,
                        aparicion=a.id,
                    )
                )
    for e in anadidos:
        if e["tipo"] == "zona":
            paginas[e["pagina"]]["zonas"].append(_rectangulo(e["caja"], estado="dibujada", nombre=""))
    for g in (g for g in graficos_ if g.en == "pagina"):
        p = paginas[g.pagina]
        estado = "oculta" if g.oculta else "queda"
        p["zonas"].append(
            _rectangulo(
                girar(g.caja, p), estado=estado, nombre=str(NOMBRES.get(g.clase, g.clase)), grafico=g.indice
            )
        )
    return paginas


def palabras(d: dict, numero: int) -> list[list]:
    """Las palabras de una página, `[inicio, fin, x, y, ancho, alto]`, en las coordenadas de la página como se ve,
    para seleccionar texto sobre su imagen (#171). Una palabra partida entre dos líneas da un rectángulo por línea."""
    from motor.extraccion import Extraido

    extraido = Extraido(d["extra"]["extraido"])
    pagina = extraido.paginas[numero]
    posiciones = extraido.posiciones
    salida = []
    for m in re.finditer(r"\w+", d["texto"]):
        a, b = m.span()
        if not any(p and p[0] == numero for p in posiciones[a:b]):
            continue
        for z in extraido.zonas(a, b):
            if z.pagina == numero:
                r = _rectangulo(girar(z.caja, pagina))
                salida.append([a, b, r["x"], r["y"], r["ancho"], r["alto"]])
    return salida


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
