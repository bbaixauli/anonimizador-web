"""Compara técnicas de limpieza de PDF con el corpus: uv run python -m evaluacion.limpieza"""

import argparse
import json
import statistics
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
import pymupdf

from evaluacion.corpus.__main__ import SALIDA as CORPUS

from .buscar import comprobar_ocr
from .inspector import inspeccionar
from .limpieza import Dato, Zona, limpiar, modo_seguro

INFORME = Path(__file__).parents[2] / "docs" / "evaluacion-limpieza.md"


# --- Técnicas de control: lo que haría una herramienta sencilla


def _zonas_texto(pdf: pymupdf.Document, datos: list[Dato]):
    for pag in pdf:
        for d in datos:
            for r in pag.search_for(d.valor):
                yield pag, r


def tapar(b: bytes, datos: list[Dato]) -> bytes:
    with pymupdf.open(stream=b) as pdf:
        for pag, r in list(_zonas_texto(pdf, datos)):
            pag.draw_rect(r, color=(0, 0, 0), fill=(0, 0, 0))
        return pdf.tobytes()


def redactar(b: bytes, datos: list[Dato], *, depurar: bool = False) -> bytes:
    """Función de redacción de PyMuPDF y, opcionalmente, su función de depuración de documentos."""
    with pymupdf.open(stream=b) as pdf:
        for pag, r in list(_zonas_texto(pdf, datos)):
            pag.add_redact_annot(r, fill=(0, 0, 0))
        for pag in pdf:
            pag.apply_redactions()
        if depurar:
            pdf.scrub()
        return pdf.tobytes(garbage=4)


TECNICAS = {
    "Tapar": tapar,
    "Redactar": redactar,
    "Redactar y depurar": lambda b, d: redactar(b, d, depurar=True),
    "Limpieza": lambda b, d: limpiar(b, d)[0],
    "Modo seguro": lambda b, d: modo_seguro(limpiar(b, d)[0]),
}


# --- Medidas sobre las anotaciones, sin buscar texto


def caracteres(pdf: pymupdf.Document) -> list[tuple]:
    return [
        (p.number, c["c"], (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2)
        for p in pdf
        for b in p.get_text("rawdict")["blocks"]
        for ln in b.get("lines", ())
        for s in ln["spans"]
        for c in s["chars"]
        if c["c"].strip()
    ]


def positivas(ficha: dict) -> list[dict]:
    return [a for a in ficha["anotaciones"] if a["clase"] == "positivo"]


def medir_texto(original: bytes, resultado: bytes, ficha: dict) -> tuple[int, int]:
    """Caracteres que siguen en las zonas anotadas y caracteres ajenos que se han perdido."""
    cajas = [(z["pagina"], *z["cuad"][0], *z["cuad"][2]) for a in positivas(ficha) for z in a["zonas"]]

    def dentro(c):
        return any(n == c[0] and x0 < c[2] < x1 and y0 < c[3] < y1 for n, x0, y0, x1, y1 in cajas)

    with pymupdf.open(stream=original) as a, pymupdf.open(stream=resultado) as b:
        antes, despues = caracteres(a), caracteres(b)
    perdidos = Counter(c[:2] for c in antes if not dentro(c)) - Counter(
        c[:2] for c in despues if not dentro(c)
    )
    return sum(dentro(c) for c in despues), perdidos.total()


def medir_pixeles(original: bytes, resultado: bytes, ficha: dict) -> tuple[int, float]:
    """Zonas anotadas que no han quedado negras y proporción de tinta ajena alterada."""
    from PIL import Image, ImageDraw

    mal, alterada, tinta = 0, 0, 0
    with pymupdf.open(stream=original) as a, pymupdf.open(stream=resultado) as b:
        for pa, pb in zip(a, b, strict=True):
            ga, gb = (
                np.frombuffer(x.samples, np.uint8).reshape(x.height, x.stride)[:, : x.width].astype(int)
                for x in (p.get_pixmap(dpi=144, colorspace="gray") for p in (pa, pb))
            )
            fuera = np.ones(ga.shape, bool)
            for an in positivas(ficha):
                for z in an["zonas"]:
                    if z["pagina"] != pa.number:
                        continue
                    for margen, destino in ((-2, None), (5, fuera)):
                        centro = np.mean(z["cuad"], 0) * 2
                        q = np.array(z["cuad"]) * 2
                        q = [tuple(p + np.sign(p - centro) * margen) for p in q]
                        m = Image.new("1", (ga.shape[1], ga.shape[0]))
                        ImageDraw.Draw(m).polygon(q, fill=1)
                        m = np.array(m)
                        if destino is None:
                            mal += bool(m.any() and gb[m].max() > 60)
                        else:
                            destino &= ~m
            oscuro = fuera & (ga < np.median(ga) - 60)
            tinta += int(oscuro.sum())
            alterada += int((oscuro & (np.abs(ga - gb) > 80)).sum())
    return mal, alterada / max(tinta, 1)


# --- Informe


def _tabla(cabecera, filas) -> str:
    return "\n".join(
        "| " + " | ".join(map(str, f)) + " |" for f in [cabecera, ["---"] * len(cabecera), *filas]
    )


def evaluar_trampas(corpus: Path, trampas: list[dict]):
    filas, totales = [], Counter()
    for t in trampas:
        b = (corpus / t["pdf"]).read_bytes()
        datos = [Dato(v) for v in dict.fromkeys([a["valor"] for a in t["anotaciones"]] + t["ocultos"])]
        fila = [f"`{t['id']}`"]
        for nombre, tecnica in TECNICAS.items():
            try:
                resultado = tecnica(b, datos)
            except RuntimeError as e:  # PyMuPDF no distingue tipos de error
                fila.append(f"error: {type(e).__name__}")
                continue
            fugas = inspeccionar(resultado, [d.valor for d in datos])
            totales[nombre] += bool(fugas)
            fila.append("**fuga**: " + ", ".join(fugas) if fugas else "limpio")
        print(f"  {t['id']}: {fila[1:]}")
        filas.append(fila)
    filas.append(["**Con fugas**", *(f"**{totales[n]} de {len(trampas)}**" for n in TECNICAS)])
    return _tabla(["Trampa", *TECNICAS], filas), totales


def main() -> None:
    ap = argparse.ArgumentParser(description="Compara técnicas de limpieza de PDF con el corpus sintético.")
    ap.add_argument("--corpus", type=Path, default=CORPUS)
    ap.add_argument("--informe", type=Path, default=INFORME)
    args = ap.parse_args()
    if not (args.corpus / "indice.json").exists():
        ap.error("no hay corpus: genéralo con uv run python -m evaluacion.corpus")
    try:
        comprobar_ocr()
    except RuntimeError as e:
        ap.error(str(e))
    indice = json.loads((args.corpus / "indice.json").read_text(encoding="utf-8"))
    tabla, _ = evaluar_trampas(args.corpus, indice["trampas"])

    resumen = {"textuales": [], "escaneados": []}
    for d in indice["documentos"]:
        ficha = json.loads((args.corpus / d["anotaciones"]).read_text(encoding="utf-8"))
        b = (args.corpus / d["pdf"]).read_bytes()
        t0 = time.perf_counter()
        if "calidad" in d:
            zonas = [
                Zona(z["pagina"], tuple(map(tuple, z["cuad"]))) for a in positivas(ficha) for z in a["zonas"]
            ]
            r, _ = limpiar(b, [], zonas)
            medida = medir_pixeles(b, r, ficha)
        else:
            r, _ = limpiar(b, [Dato(v) for v in dict.fromkeys(a["valor"] for a in positivas(ficha))])
            medida = medir_texto(b, r, ficha)
        resumen["escaneados" if "calidad" in d else "textuales"].append((*medida, time.perf_counter() - t0))
        print(f"  {d['id']}: {medida}")
    tx, es = resumen["textuales"], resumen["escaneados"]
    medidas = _tabla(
        ["Documentos", "Datos que quedan", "Contenido ajeno afectado", "Segundos por documento (mediana)"],
        [
            [f"{len(tx)} textuales", f"{sum(m[0] for m in tx)} caracteres", f"{sum(m[1] for m in tx)} caracteres",
             f"{statistics.median(m[2] for m in tx):.1f}".replace(".", ",")],
            [f"{len(es)} escaneados", f"{sum(m[0] for m in es)} zonas",
             f"{100 * max(m[1] for m in es):.2f} % de la tinta, en el peor caso".replace(".", ","),
             f"{statistics.median(m[2] for m in es):.1f}".replace(".", ",")],
        ],
    )  # fmt: skip
    args.informe.parent.mkdir(parents=True, exist_ok=True)
    plantilla = (Path(__file__).parent / "informe.md").read_text(encoding="utf-8")
    for clave, valor in {
        "FECHA": f"{datetime.now():%d/%m/%Y}", "VERSION": pymupdf.VersionBind if hasattr(pymupdf, "VersionBind")
        else pymupdf.__version__,
        "TRAMPAS": tabla, "MEDIDAS": medidas,
    }.items():  # fmt: skip
        plantilla = plantilla.replace("{{" + clave + "}}", valor)
    args.informe.write_text(plantilla, encoding="utf-8")
    print(f"Informe: {args.informe}")


if __name__ == "__main__":
    main()
