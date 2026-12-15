"""Evalúa la detección sobre el corpus: uv run python -m evaluacion.deteccion --ayuda"""

import argparse
import itertools
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx

from evaluacion.corpus.__main__ import SALIDA as CORPUS
from motor import red, reglas
from motor.deteccion import combinar
from motor.infotipos import CONTEXTUALES, INFOTIPOS
from motor.llm import FORMATOS, DetectorLLM, ErrorLLM, Modelo, Uso

from . import informe
from .metricas import Resultado

RAIZ = Path(__file__).parents[2]
CARACTERES_PAGINA = 3000


@dataclass
class Caso:
    id: str
    texto: str
    anotaciones: list[dict]


@dataclass
class Prueba:
    nombre: str
    modelo: str | None
    resultado: Resultado
    paginas: float
    tamano: int | None = None
    solape: int | None = None
    segundos: float = 0.0
    uso: Uso | None = None
    formato: str = ""
    fallidos: list[str] | None = None


def cargar(corpus: Path, agrupar: int) -> list[Caso]:
    """Lee los textos anotados y une varios en cada caso para obtener documentos largos."""
    ruta = corpus / "indice.json"
    if not ruta.exists():
        raise SystemExit(f"No hay corpus en {corpus}. Genéralo con: uv run python -m evaluacion.corpus")
    indice = json.loads(ruta.read_text(encoding="utf-8"))
    fichas = [d for d in indice["documentos"] if "calidad" not in d]
    # Se ordena por variante para que cada grupo mezcle tipos de documento.
    fichas.sort(key=lambda d: (d["id"].rsplit("-", 1)[1].zfill(6), d["id"]))
    casos = []
    for grupo in itertools.batched(fichas, agrupar):
        texto, anotaciones = "", []
        for f in grupo:
            texto += "\n\n" if texto else ""
            for a in json.loads((corpus / f["anotaciones"]).read_text(encoding="utf-8"))["anotaciones"]:
                anotaciones.append(
                    a | {"inicio": a["inicio"] + len(texto), "fin": a["fin"] + len(texto), "zonas": []}
                )
            texto += (corpus / f["texto"]).read_text(encoding="utf-8")
        casos.append(Caso("+".join(f["id"] for f in grupo), texto, anotaciones))
    return casos


def evaluar_reglas(casos: list[Caso], umbral: float) -> Prueba:
    r, t0 = Resultado(), time.perf_counter()
    for c in casos:
        r.anadir(c.texto, c.anotaciones, reglas.detectar(c.texto, umbral))
    paginas = sum(len(c.texto) for c in casos) / CARACTERES_PAGINA
    return Prueba(f"Reglas, umbral {umbral}", None, r, paginas, segundos=time.perf_counter() - t0)


def evaluar_llm(casos: list[Caso], detector: DetectorLLM, umbral: float) -> list[Prueba]:
    """Una sola pasada por el modelo permite medir el LLM solo y combinado con las reglas."""
    solo, ambos, uso, fallidos, segundos = Resultado(), Resultado(), Uso(), [], 0.0
    for n, c in enumerate(casos, 1):
        t0 = time.perf_counter()
        try:
            detecciones, u = detector.detectar(c.texto)
            del_reglas = reglas.detectar(c.texto, umbral)
            combinadas = combinar(del_reglas, detecciones)
            for campo in ("llamadas", "reintentos", "tokens_entrada", "tokens_salida", "sin_uso"):
                setattr(uso, campo, getattr(uso, campo) + getattr(u, campo))
            uso.latencias += u.latencias
            uso.no_localizadas += u.no_localizadas
            estado = f"{len(detecciones)} detecciones"
        except ErrorLLM as e:
            # En la aplicación el trabajo fallaría entero; aquí cuenta como nada detectado.
            detecciones, combinadas = [], []
            fallidos.append(f"{c.id}: {e} {e.detalle}".strip())
            estado = f"FALLO: {e}"
        dt = time.perf_counter() - t0
        segundos += dt
        print(f"  [{n}/{len(casos)}] {dt:.1f} s, {estado}", file=sys.stderr)
        solo.anadir(c.texto, c.anotaciones, detecciones)
        ambos.anadir(c.texto, c.anotaciones, combinadas)
    paginas = sum(len(c.texto) for c in casos) / CARACTERES_PAGINA
    comun = dict(  # noqa: C408
        modelo=detector.modelo.nombre, paginas=paginas, tamano=detector.tamano, solape=detector.solape,
        segundos=segundos, uso=uso, formato=detector.modelo.formato, fallidos=fallidos,
    )  # fmt: skip
    return [Prueba("LLM", resultado=solo, **comun), Prueba("Reglas + LLM", resultado=ambos, **comun)]


def _lista(tipo):
    return lambda v: [tipo(x.strip()) for x in v.split(",") if x.strip()]


def argumentos() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="evaluacion.deteccion",
        description="Compara la detección con reglas, con un LLM y con ambos sobre el corpus sintético.",
        epilog="La conexión se configura con LITELLM_BASE_URL y LITELLM_API_KEY.",
        add_help=False,
    )
    ap.add_argument("-h", "--ayuda", "--help", action="help", help="muestra esta ayuda")
    ap.add_argument("--listar-modelos", action="store_true", help="muestra los modelos de LiteLLM y termina")
    ap.add_argument(
        "--modelos", type=_lista(str), default=[], help="separados por comas; sin modelos, solo reglas"
    )
    ap.add_argument("--fragmentos", type=_lista(int), default=[3000], help="tamaños en caracteres")
    ap.add_argument("--solapes", type=_lista(int), default=[200], help="solapamientos en caracteres")
    ap.add_argument("--infotipos-llm", choices=("todos", "contexto"), default="todos",
                    help="pedir al modelo todos los infotipos o solo los que dependen del contexto")  # fmt: skip
    ap.add_argument("--formato", choices=("auto", *FORMATOS), default="auto", help="salida estructurada")
    ap.add_argument("--parametros", type=json.loads, default=None,
                    help='JSON que se añade a la petición; por defecto {"temperature": 0}')  # fmt: skip
    ap.add_argument("--umbral", type=float, default=0.5, help="confianza mínima de las reglas al combinarlas")
    ap.add_argument("--agrupar", type=int, default=5, help="documentos que se unen en cada caso")
    ap.add_argument("--limite", type=int, help="evalúa solo los primeros casos")
    ap.add_argument("--concurrencia", type=int, default=4, help="fragmentos simultáneos")
    ap.add_argument("--espera", type=float, default=300, help="segundos máximos por petición")
    ap.add_argument("--corpus", type=Path, default=CORPUS)
    ap.add_argument("--informe", type=Path, default=RAIZ / "docs" / "evaluacion-deteccion.md")
    args = ap.parse_args()
    if args.agrupar < 1 or args.concurrencia < 1 or (args.limite is not None and args.limite < 1):
        ap.error("--agrupar, --concurrencia y --limite deben ser al menos 1")
    if args.parametros is not None and not isinstance(args.parametros, dict):
        ap.error("--parametros debe ser un objeto JSON")
    for t, s in itertools.product(args.fragmentos, args.solapes):
        if not 0 <= s < t / 2:
            ap.error(f"el solape {s} debe ser menor que la mitad del fragmento {t}")
    return args


def conectar(espera: float) -> httpx.Client:
    url = os.environ.get("LITELLM_BASE_URL", "").strip()
    if not url:
        raise SystemExit("Falta LITELLM_BASE_URL, por ejemplo: https://litellm.example.org/v1")
    clave = os.environ.get("LITELLM_API_KEY", "").strip()
    # Como la aplicación: el proxy de HTTPS_PROXY y NO_PROXY, y la autoridad de la organización, si la hay.
    autoridad = os.environ.get("CERTIFICADO_CA", "").strip()
    if autoridad and not Path(autoridad).is_file():
        raise SystemExit(f"CERTIFICADO_CA no es un fichero: {autoridad}")
    return red.cliente(
        autoridad,
        base_url=url.rstrip("/") + "/",
        headers={"Authorization": f"Bearer {clave}"} if clave else {},
        timeout=httpx.Timeout(espera, connect=10),
    )


def modelos_disponibles(cliente: httpx.Client) -> list[str]:
    try:
        r = cliente.get("models")
        r.raise_for_status()
        return sorted(m["id"] for m in r.json()["data"])
    except httpx.HTTPStatusError as e:
        raise SystemExit(f"LiteLLM responde HTTP {e.response.status_code} al listar los modelos.") from e
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise SystemExit(f"No se pueden listar los modelos de LiteLLM ({red.causa(e)}).") from e


def main() -> None:
    args = argumentos()
    if args.listar_modelos:
        with conectar(args.espera) as cliente:
            print("\n".join(modelos_disponibles(cliente)))
        return
    casos = cargar(args.corpus, args.agrupar)[: args.limite]
    pruebas = [evaluar_reglas(casos, u) for u in (0.5, 0.7, 0.9)]
    if args.modelos:
        with conectar(args.espera) as cliente:
            for modelo, tamano, solape in itertools.product(args.modelos, args.fragmentos, args.solapes):
                print(f"{modelo}, fragmento {tamano}, solape {solape}", file=sys.stderr)
                detector = DetectorLLM(
                    Modelo(cliente, modelo, formato=args.formato, parametros=args.parametros),
                    tamano=tamano, solape=solape,
                    infotipos={i: INFOTIPOS[i].descripcion
                               for i in (CONTEXTUALES if args.infotipos_llm == "contexto" else INFOTIPOS)},
                    concurrencia=args.concurrencia,
                )  # fmt: skip
                pruebas += evaluar_llm(casos, detector, args.umbral)
    ahora = datetime.now()
    brutos = Path(__file__).parent / "resultados" / f"{ahora:%Y%m%d-%H%M%S}.json"
    informe.guardar_json(brutos, pruebas)
    args.informe.parent.mkdir(parents=True, exist_ok=True)
    args.informe.write_text(informe.markdown(pruebas, casos, args, ahora), encoding="utf-8")
    print(informe.resumen(pruebas))
    print(f"\nInforme: {args.informe}\nDatos:   {brutos}")


if __name__ == "__main__":
    main()
