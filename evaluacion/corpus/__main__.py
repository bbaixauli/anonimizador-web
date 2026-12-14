"""Genera el corpus: uv run python -m evaluacion.corpus"""

import argparse
import json
import random
import shutil
from dataclasses import asdict
from pathlib import Path

import numpy as np

from . import trampa
from .datos import Datos
from .escaneado import CALIDADES, escanear
from .pdf import componer, guardar
from .plantillas import TIPOS

SALIDA = Path(__file__).parent / "salida"
MARCA = ".corpus-sintetico"


def _json(ruta: Path, contenido) -> None:
    ruta.write_text(json.dumps(contenido, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def preparar(destino: Path) -> None:
    """Vacía el destino solo si lo creó este programa."""
    if destino.exists() and any(destino.iterdir()):
        if not (destino / MARCA).exists():
            raise SystemExit(f"{destino} no está vacío y no es un corpus generado: elige otro directorio.")
        shutil.rmtree(destino)
    for sub in ("textos", "pdf", "escaneados", "trampa"):
        (destino / sub).mkdir(parents=True)
    (destino / MARCA).touch()


def generar(destino: Path, semilla: int = 1, variantes: int = 4) -> dict:
    preparar(destino)
    indice = {"semilla": semilla, "variantes": variantes, "documentos": [], "trampas": []}

    def registrar(carpeta: str, id: str, tipo: str, anotaciones: list[dict], **extra) -> None:
        ficha = {"id": id, "tipo": tipo, "texto": f"textos/{id.split('__')[0]}.txt", **extra}
        _json(destino / carpeta / f"{id}.json", ficha | {"anotaciones": anotaciones})
        indice["documentos"].append(ficha | {"anotaciones": f"{carpeta}/{id}.json"})

    for tipo, plantilla in TIPOS.items():
        for n in range(1, variantes + 1):
            id = f"{tipo}-{n:02d}"
            doc = plantilla(id, Datos(random.Random(f"{semilla}/{id}")))
            (destino / "textos" / f"{id}.txt").write_text(doc.texto, encoding="utf-8")
            with componer(doc) as pdf:
                guardar(pdf, destino / "pdf" / f"{id}.pdf")
                anotaciones = [asdict(a) for a in doc.anotaciones]
                registrar("pdf", id, tipo, anotaciones, pdf=f"pdf/{id}.pdf")
                if n > 1:  # basta una variante de cada tipo para cubrir todas las calidades
                    continue
                for calidad, config in CALIDADES.items():
                    rng = np.random.default_rng([semilla, *f"{id}/{calidad}".encode()])
                    esc, transformadas = escanear(pdf, anotaciones, config, rng)
                    eid = f"{id}__{calidad}"
                    with esc:
                        guardar(esc, destino / "escaneados" / f"{eid}.pdf")
                    registrar(
                        "escaneados", eid, tipo, transformadas, pdf=f"escaneados/{eid}.pdf", calidad=calidad
                    )

    for id, (aplicar, descripcion) in (trampa.TRAMPAS | trampa.SOBRE_FICHERO).items():
        doc, nombre, dni = trampa.documento(id, Datos(random.Random(f"{semilla}/trampa/{id}")))
        ruta = destino / "trampa" / f"{id}.pdf"
        ocultos = None
        with componer(doc) as pdf:
            if id in trampa.SOBRE_FICHERO:
                aplicar(pdf, ruta, nombre, dni)
            else:
                ocultos = aplicar(pdf, nombre, dni)
                guardar(pdf, ruta)
        ocultos = ocultos or ([dni] if id == "codigo_barras" else [nombre, dni])
        indice["trampas"].append({"id": id, "descripcion": descripcion, "pdf": f"trampa/{id}.pdf", "ocultos": ocultos,
                                  "anotaciones": [asdict(a) for a in doc.anotaciones]})  # fmt: skip

    _json(destino / "indice.json", indice)
    return indice


def main() -> None:
    ap = argparse.ArgumentParser(description="Genera el corpus sintético de evaluación.")
    ap.add_argument("--salida", type=Path, default=SALIDA)
    ap.add_argument("--semilla", type=int, default=1)
    ap.add_argument("--variantes", type=int, default=4, help="documentos por tipo")
    args = ap.parse_args()
    if args.variantes < 1:
        ap.error("--variantes debe ser al menos 1")
    indice = generar(args.salida, args.semilla, args.variantes)
    print(f"{len(indice['documentos'])} documentos y {len(indice['trampas'])} trampas en {args.salida}")


if __name__ == "__main__":
    main()
