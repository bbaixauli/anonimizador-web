"""Compara la lectura de escaneados: uv run python -m evaluacion.ocr --help"""

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pymupdf
from PIL import Image

from evaluacion.corpus.__main__ import SALIDA as CORPUS
from evaluacion.corpus.escaneado import CALIDADES
from evaluacion.deteccion.__main__ import conectar, modelos_disponibles
from evaluacion.deteccion.llm import ErrorLLM
from evaluacion.limpieza.buscar import comprobar_ocr, normalizar

from .combinar import combinar
from .medidas import Dato, Medida, cubierta, datos_de_pagina, mascara, medir
from .pagina import Corregida, Lectura, Palabra, corregir, leer, llevar_al_original
from .vision import CONVENCIONES, LectorVision, Linea, Transcripcion

RAIZ = Path(__file__).parents[2]
DIRECTO, CORREGIDO = "Tesseract, página tal cual", "Tesseract, página corregida"
IDEAL = "Tesseract + lectura perfecta (simulada)"
UMBRALES = (50, 60, 70, 80, 85, 90)


@dataclass
class Pagina:
    id: str
    calidad: str
    ppp: int
    img: Image.Image
    datos: list[Dato]
    texto: str
    ideal: list[Linea]
    corregida: Corregida | None = None
    lectura: Lectura | None = None
    medidas: dict[str, Medida] = field(default_factory=dict)
    segundos: dict[str, float] = field(default_factory=dict)
    fallos: list[str] = field(default_factory=list)


def lineas_visuales(pag: pymupdf.Page) -> list[Linea]:
    """Texto real de la página, línea a línea, como lo devolvería un lector sin errores."""
    lineas: dict[int, list] = defaultdict(list)
    for p in pag.get_text("words"):
        lineas[round(p[3])].append(p)
    return [Linea(" ".join(p[4] for p in sorted(ps))) for _, ps in sorted(lineas.items())]


def cargar(corpus: Path) -> list[Pagina]:
    ruta = corpus / "indice.json"
    if not ruta.exists():
        raise SystemExit(f"No hay corpus en {corpus}. Genéralo con: uv run python -m evaluacion.corpus")
    paginas = []
    for d in json.loads(ruta.read_text(encoding="utf-8"))["documentos"]:
        if "calidad" not in d:
            continue
        base, ppp = d["id"].split("__")[0], CALIDADES[d["calidad"]].ppp
        limpias = json.loads((corpus / "pdf" / f"{base}.json").read_text(encoding="utf-8"))["anotaciones"]
        escaneadas = json.loads((corpus / d["anotaciones"]).read_text(encoding="utf-8"))["anotaciones"]
        with (
            pymupdf.open(corpus / "pdf" / f"{base}.pdf") as limpio,
            pymupdf.open(corpus / d["pdf"]) as escaneado,
        ):
            for a, b in zip(limpio, escaneado, strict=True):
                x = b.get_pixmap(dpi=ppp, colorspace="gray")
                paginas.append(Pagina(
                    f"{d['id']}, página {a.number + 1}", d["calidad"], ppp,
                    Image.frombytes("L", (x.width, x.height), x.samples),
                    datos_de_pagina(a, limpias, escaneadas, ppp / 72), a.get_text(), lineas_visuales(a),
                ))  # fmt: skip
    return paginas


def evaluar_tesseract(p: Pagina) -> Pagina:
    def medida(*lecturas):
        return medir(list(lecturas), p.datos, p.texto, p.img.size, p.ppp)

    t0 = time.perf_counter()
    directa = leer(p.img)
    p.segundos[DIRECTO] = time.perf_counter() - t0
    p.medidas[DIRECTO], _ = medida(directa.palabras)
    t0 = time.perf_counter()
    p.corregida = corregir(p.img, p.ppp)
    p.lectura = leer(p.corregida.img)
    p.segundos[CORREGIDO] = time.perf_counter() - t0
    propias = llevar_al_original(p.lectura.palabras, p.corregida)
    p.medidas[CORREGIDO], p.fallos = medida(propias)
    ideal = combinar(p.lectura.palabras, p.ideal)
    p.medidas[IDEAL], _ = medida(propias, llevar_al_original(ideal.palabras, p.corregida))
    return p


# --- Modelo con visión


@dataclass
class Modelo:
    nombre: str
    paginas: int = 0
    fallidas: list[str] = field(default_factory=list)
    segundos: list[float] = field(default_factory=list)
    tokens: list[tuple[int, int]] = field(default_factory=list)
    sin_tokens: int = 0
    sin_situar: list[str] = field(default_factory=list)
    aproximadas: int = 0
    lineas: int = 0
    lineas_sin_caja: int = 0
    inventadas: int = 0
    convencion: str = ""
    coordenadas: dict[str, tuple[int, int, list[float]]] = field(default_factory=dict)

    @property
    def sola(self) -> str:
        return f"{self.nombre}, solo visión"

    @property
    def junto(self) -> str:
        return f"Tesseract + {self.nombre}"


def _rectangulos(t: Transcripcion, convencion: str, tamano: tuple[int, int]) -> list[tuple[Linea, tuple]]:
    """Cajas del modelo en píxeles de la imagen corregida."""
    ex, ey = tamano[0] / t.tamano[0], tamano[1] / t.tamano[1]
    salida = []
    for linea in t.lineas:
        if linea.caja:
            x0, y0, x1, y1 = CONVENCIONES[convencion](linea.caja, *t.tamano)
            x0, y0, x1, y1 = x0 * ex, y0 * ey, x1 * ex, y1 * ey
            salida.append((linea, ((x0, y0), (x1, y0), (x1, y1), (x0, y1))))
    return salida


def medir_coordenadas(
    paginas: list[tuple[Pagina, Transcripcion]], convencion: str
) -> tuple[int, int, list[float]]:
    """Datos leídos por el modelo, cuántos quedan dentro de la caja de su línea y alturas relativas de las cajas."""
    leidos = dentro = 0
    alturas = []
    for p, t in paginas:
        altos = [q.cuad[3][1] - q.cuad[0][1] for q in p.lectura.palabras]
        normal = statistics.median(altos) if altos else 1
        cajas = _rectangulos(t, convencion, p.corregida.img.size)
        alturas += [(c[3][1] - c[0][1]) / normal for _, c in cajas]
        for d in p.datos:
            valor = normalizar(d.valor)
            suyas = [c for linea, c in cajas if valor in normalizar(linea.texto)]
            if suyas:
                leidos += 1
                originales = [tuple(p.corregida.al_original(q) for q in c) for c in suyas]
                dentro += cubierta(mascara(p.img.size, originales, 0), d.tinta) >= 0.97
    return leidos, dentro, alturas


def evaluar_modelo(nombre: str, lector: LectorVision, paginas: list[Pagina], concurrencia: int) -> Modelo:
    m = Modelo(nombre)

    def transcribir(p: Pagina):
        try:
            return p, lector.leer(p.corregida.img)
        except ErrorLLM as e:
            return p, e

    hechas: list[tuple[Pagina, Transcripcion]] = []
    with ThreadPoolExecutor(concurrencia) as ex:
        for p, t in ex.map(transcribir, paginas):
            m.paginas += 1
            propias = llevar_al_original(p.lectura.palabras, p.corregida)
            if isinstance(t, ErrorLLM):
                print(f"  {p.id}: FALLO: {t}", file=sys.stderr)
                m.fallidas.append(f"{p.id}: {t}")
                # Sin respuesta, la aplicación seguiría solo con Tesseract.
                p.medidas[m.junto] = p.medidas[CORREGIDO]
                p.medidas[m.sola] = medir([[]], p.datos, p.texto, p.img.size, p.ppp)[0]
                continue
            print(f"  {p.id}: {t.segundos:.1f} s, {len(t.lineas)} líneas", file=sys.stderr)
            hechas.append((p, t))
            m.segundos.append(t.segundos)
            if t.tokens:
                m.tokens.append(t.tokens)
            else:
                m.sin_tokens += 1
            m.lineas += len(t.lineas)
            m.lineas_sin_caja += sum(x.caja is None for x in t.lineas)
            c = combinar(p.lectura.palabras, t.lineas)
            m.sin_situar += [f"{p.id}: {x}" for x in c.sin_situar]
            m.aproximadas += c.aproximadas
            situadas = llevar_al_original(c.palabras, p.corregida)
            p.medidas[m.junto], _ = medir([propias, situadas], p.datos, p.texto, p.img.size, p.ppp)
    m.coordenadas = {c: medir_coordenadas(hechas, c) for c in CONVENCIONES}
    m.convencion = max(m.coordenadas, key=lambda c: m.coordenadas[c][1])
    for p, t in hechas:
        # Cada línea es una sola unidad: el modelo no dice dónde está cada palabra.
        unidades = [
            Palabra(x.texto, tuple(p.corregida.al_original(q) for q in c), n)
            for n, (x, c) in enumerate(_rectangulos(t, m.convencion, p.corregida.img.size))
        ]
        p.medidas[m.sola], _ = medir([unidades], p.datos, p.texto, p.img.size, p.ppp)
        m.inventadas += p.medidas[m.sola].sobrantes
    return m


# --- Informe


def _pct(a: float, b: float) -> str:
    return f"{int(1000 * a / b) / 10:.1f} %".replace(".", ",") if b else "—"


def _tabla(cabecera, filas) -> str:
    return "\n".join(
        "| " + " | ".join(map(str, f)) + " |" for f in [cabecera, ["---"] * len(cabecera), *filas]
    )


def _suma(paginas, estrategia: str) -> Medida:
    return sum((p.medidas[estrategia] for p in paginas), Medida())


def _comparacion(paginas, estrategias) -> str:
    filas = []
    for e in estrategias:
        m = _suma(paginas, e)
        filas.append([e, _pct(m.acertadas, m.palabras), m.sobrantes, _pct(m.leidos, m.datos),
                      _pct(m.borrables, m.datos), _pct(m.aproximados, m.datos)])  # fmt: skip
    return _tabla(["Estrategia", "Palabras acertadas", "Palabras de más", "Datos leídos", "Datos borrables",
                   "Borrables admitiendo erratas"], filas)  # fmt: skip


def _por_calidad(paginas, estrategias) -> str:
    filas = []
    for c, config in CALIDADES.items():
        suyas = [p for p in paginas if p.calidad == c]
        if suyas:
            valores = [_suma(suyas, e) for e in estrategias]
            confianza = statistics.mean(p.lectura.confianza for p in suyas)
            filas.append([c, config.ppp, f"{confianza:.0f}", *(_pct(m.borrables, m.datos) for m in valores)])
    return _tabla(["Calidad", "ppp", "Confianza media", *estrategias], filas)


def _confianzas(paginas) -> str:
    """Utilidad de la confianza de Tesseract para avisar de que un dato está mal leído."""
    mal, bien = [], []
    for p in paginas:
        propias = llevar_al_original(p.lectura.palabras, p.corregida)
        mascaras = [(q, mascara(p.img.size, [q.cuad], 0)) for q in propias] if p.fallos else []
        fallidos = set(p.fallos)
        for d in p.datos:
            if not mascaras:
                mascaras = [(q, mascara(p.img.size, [q.cuad], 0)) for q in propias]
            minimas = [q.confianza for q, m in mascaras if cubierta(m, d.tinta) > 0.03]
            (mal if d.valor in fallidos else bien).append(min(minimas, default=0))
    filas = [[f"menos de {u}", _pct(sum(c < u for c in mal), len(mal)), _pct(sum(c < u for c in bien), len(bien))]
             for u in UMBRALES]  # fmt: skip
    return _tabla(["Confianza de su peor palabra", f"Datos mal leídos que se avisan ({len(mal)})",
                   f"Datos bien leídos que se avisan ({len(bien)})"], filas)  # fmt: skip


def _modelos(modelos: list[Modelo]) -> str:
    if not modelos:
        return (
            "## Modelo con visión: pendiente\n\nEsta ejecución no incluye ningún modelo. Las instrucciones están en "
            "`evaluacion/ocr/README.md`."
        )
    rendimiento, coordenadas = [], []
    for m in modelos:
        tokens = m.tokens and not m.sin_tokens
        rendimiento.append([
            m.nombre, f"{len(m.fallidas)} de {m.paginas}",
            f"{statistics.median(m.segundos):.1f}".replace(".", ",") if m.segundos else "—",
            round(statistics.mean(a for a, _ in m.tokens)) if tokens else "n/d",
            round(statistics.mean(b for _, b in m.tokens)) if tokens else "n/d",
            m.inventadas, f"{len(m.sin_situar)} de {m.lineas}", m.aproximadas,
        ])  # fmt: skip
        leidos, dentro, alturas = m.coordenadas[m.convencion]
        coordenadas.append([
            m.nombre, m.convencion, f"{m.lineas_sin_caja} de {m.lineas}", leidos, _pct(dentro, leidos),
            f"{statistics.median(alturas):.1f}".replace(".", ",") if alturas else "—",
        ])  # fmt: skip
    partes = [
        "## Modelo con visión",
        _tabla(["Modelo", "Páginas fallidas", "Segundos por página", "Tokens de entrada", "Tokens de salida",
                "Palabras de más", "Líneas sin situar", "Palabras situadas por hueco"], rendimiento),
        "### Precisión de sus coordenadas",
        _tabla(["Modelo", "Formato que mejor encaja", "Líneas sin caja válida", "Datos leídos con caja",
                "Datos dentro de su caja", "Altura de la caja respecto a la letra"], coordenadas),
        "Una altura muy superior a 1,5 indica que la caja abarca más de una línea y taparía texto ajeno.",
    ]  # fmt: skip
    detalles = [f"- {m.nombre}, {x}" for m in modelos for x in m.fallidas[:10]]
    detalles += [f"- {m.nombre}, sin situar en {x}" for m in modelos for x in m.sin_situar[:10]]
    return "\n\n".join(partes + (["### Incidencias", "\n".join(detalles)] if detalles else []))


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="evaluacion.ocr",
        description="Compara Tesseract y modelos con visión en los documentos escaneados del corpus.",
        epilog="La conexión se configura con LITELLM_BASE_URL y LITELLM_API_KEY.",
    )
    ap.add_argument("--listar-modelos", action="store_true", help="muestra los modelos de LiteLLM y termina")
    ap.add_argument(
        "--modelos", default="", help="modelos con visión, separados por comas; sin ellos, solo Tesseract"
    )
    ap.add_argument("--lado", type=int, default=2000, help="lado máximo, en píxeles, de la imagen enviada")
    ap.add_argument("--sin-esquema", action="store_true", help="no pedir salida estructurada")
    ap.add_argument(
        "--parametros", type=json.loads, help='JSON añadido a la petición; por defecto {"temperature": 0}'
    )
    ap.add_argument("--limite", type=int, help="evalúa solo las primeras páginas")
    ap.add_argument("--concurrencia", type=int, default=2, help="páginas simultáneas en el modelo")
    ap.add_argument("--espera", type=float, default=300, help="segundos máximos por petición")
    ap.add_argument("--corpus", type=Path, default=CORPUS)
    ap.add_argument("--informe", type=Path, default=RAIZ / "docs" / "evaluacion-ocr.md")
    args = ap.parse_args()
    if args.lado < 100 or args.concurrencia < 1 or (args.limite is not None and args.limite < 1):
        ap.error("--lado debe ser al menos 100, y --concurrencia y --limite, al menos 1")
    if args.parametros is not None and not isinstance(args.parametros, dict):
        ap.error("--parametros debe ser un objeto JSON")
    if args.listar_modelos:
        with conectar(args.espera) as cliente:
            print("\n".join(modelos_disponibles(cliente)))
        return
    try:
        comprobar_ocr()
    except RuntimeError as e:
        ap.error(str(e))
    nombres = [x.strip() for x in args.modelos.split(",") if x.strip()]
    cliente = conectar(args.espera) if nombres else None  # falla pronto si falta la configuración

    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as ex:
        paginas = list(ex.map(evaluar_tesseract, cargar(args.corpus)[: args.limite]))
    modelos = []
    for nombre in nombres:
        print(nombre, file=sys.stderr)
        lector = LectorVision(cliente, nombre, lado=args.lado, estructurado=not args.sin_esquema,
                              parametros=args.parametros)  # fmt: skip
        modelos.append(evaluar_modelo(nombre, lector, paginas, args.concurrencia))
    if cliente:
        cliente.close()

    estrategias = [DIRECTO, CORREGIDO, *(x for m in modelos for x in (m.sola, m.junto)), IDEAL]
    total = _suma(paginas, CORREGIDO)
    comparacion = _comparacion(paginas, estrategias)
    sustituciones = {
        "FECHA": f"{datetime.now():%d/%m/%Y}", "PAGINAS": str(len(paginas)), "DATOS": str(total.datos),
        "COMPARACION": comparacion,
        "CALIDADES": _por_calidad(paginas, [e for e in estrategias if "solo visión" not in e]),
        "SITUADOS": _pct(total.situados, total.datos), "CONFIANZA": _confianzas(paginas), "MODELOS": _modelos(modelos),
        "SEGUNDOS": f"{statistics.median(p.segundos[CORREGIDO] for p in paginas):.1f}".replace(".", ","),
    }  # fmt: skip
    texto = (Path(__file__).parent / "informe.md").read_text(encoding="utf-8")
    for clave, valor in sustituciones.items():
        texto = texto.replace("{{" + clave + "}}", valor)
    args.informe.parent.mkdir(parents=True, exist_ok=True)
    args.informe.write_text(texto, encoding="utf-8")
    print(f"{comparacion}\n\nInforme: {args.informe}")


if __name__ == "__main__":
    main()
