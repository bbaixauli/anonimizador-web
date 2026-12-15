"""Prueba de carga por la API: uv run python -m evaluacion.carga --help

Cada token es una persona que envía a la vez sus lotes de documentos generados, espera a que terminen y
descarga el ZIP. Al final resume tiempos, ritmo y errores. Prepara antes la instalación con `preparar.py`.
"""

import argparse
import io
import json
import statistics
import sys
import threading
import time
import zipfile
from dataclasses import dataclass, field

import httpx
import pymupdf

from .modelo_falso import NOMBRES

PARRAFO = (
    "En la ciudad de Valencia, comparece D.ª {nombre}, con DNI {dni} y teléfono 6{telefono}, que expone que "
    "en relación con el expediente {expediente} solicita la revisión de la resolución dictada. Se adjunta la "
    "documentación acreditativa y se notifica a {otro}, correo {correo}. "
)


def dni(n: int) -> str:
    return f"{n:08d}{'TRWAGMYFPDXBNJZSQVHLCKE'[n % 23]}"


def documento(i: int, paginas: int) -> bytes:
    doc = pymupdf.open()
    for p in range(paginas):
        texto = "".join(
            PARRAFO.format(
                nombre=NOMBRES[(i + p + k) % 4],
                otro=NOMBRES[(i + p + k + 1) % 4],
                dni=dni(10_000_000 + i * 31 + p * 7 + k),
                telefono=f"{(i * 7919 + p * 31 + k) % 10**8:08d}",
                expediente=f"{2026}/{i:05d}-{p}",
                correo=f"persona{(i + k) % 97}@ejemplo.test",
            )
            for k in range(6)
        )
        doc.new_page().insert_textbox(pymupdf.Rect(60, 60, 535, 780), texto, fontsize=10)
    return doc.tobytes()


@dataclass
class Resultado:
    persona: int
    lote: int
    documentos: int = 0
    terminados: int = 0
    fallidos: int = 0
    errores: list[str] = field(default_factory=list)
    envio: float = 0  # segundos en aceptar el lote
    total: float = 0  # segundos desde el envío hasta el ZIP descargado
    estado: str = ""


def persona(
    base: str, token: str, n: int, lotes: int, documentos: int, paginas: int, verificar, salida: list
):
    cliente = httpx.Client(
        base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=600, verify=verificar
    )
    for lote in range(1, lotes + 1):
        r = Resultado(n, lote, documentos)
        ficheros = [
            ("ficheros", (f"d{i}.pdf", documento(n * 1000 + i, paginas), "application/pdf"))
            for i in range(documentos)
        ]
        inicio = time.monotonic()
        try:
            respuesta = cliente.post(
                "lotes/", files=ficheros, headers={"Idempotency-Key": f"carga-{n}-{lote}-{inicio}"}
            )
            r.envio = time.monotonic() - inicio
            if respuesta.status_code != 201:
                r.estado, r.errores = f"HTTP {respuesta.status_code}", [respuesta.text[:200]]
                salida.append(r)
                continue
            pk = respuesta.json()["id"]
            while True:
                time.sleep(5)
                estado = cliente.get(f"lotes/{pk}/").json()
                if estado["estado"] not in ("en_cola", "en_proceso"):
                    break
            r.estado = estado["estado"]
            r.terminados = sum(d["estado"] == "terminado" for d in estado["documentos"])
            r.fallidos = sum(d["estado"] == "fallido" for d in estado["documentos"])
            r.errores = sorted({d["error"]["codigo"] for d in estado["documentos"] if d["error"]})
            z = cliente.get(f"lotes/{pk}/zip/")
            if z.status_code == 200:
                nombres = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
                if len(nombres) != r.terminados + 1:
                    r.errores.append(f"zip con {len(nombres)} ficheros")
            else:
                r.errores.append(f"zip HTTP {z.status_code}")
            r.total = time.monotonic() - inicio
            cliente.delete(f"lotes/{pk}/")
        except httpx.HTTPError as e:
            r.estado, r.errores = "sin respuesta", [type(e).__name__]
        salida.append(r)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://localhost:8000/api/v1/", help="dirección de la API")
    p.add_argument("--tokens", type=argparse.FileType(), required=True, help="fichero con un token por línea")
    p.add_argument("--personas", type=int, help="cuántas envían a la vez (por defecto, una por token)")
    p.add_argument("--lotes", type=int, default=1, help="lotes seguidos de cada persona")
    p.add_argument("--documentos", type=int, default=100, help="documentos por lote")
    p.add_argument("--paginas", type=int, default=2, help="páginas por documento")
    p.add_argument("--ca", help="certificado de la autoridad, si el servidor usa uno propio")
    p.add_argument("--json", help="guarda aquí los resultados")
    a = p.parse_args()
    tokens = [t.strip() for t in a.tokens if t.strip()][: a.personas]
    resultados: list[Resultado] = []
    inicio = time.monotonic()
    hilos = [
        threading.Thread(
            target=persona,
            args=(a.url, t, n, a.lotes, a.documentos, a.paginas, a.ca or True, resultados),
        )
        for n, t in enumerate(tokens, 1)
    ]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    duracion = time.monotonic() - inicio
    documentos = sum(r.terminados for r in resultados)
    tiempos = [r.total for r in resultados if r.total]
    resumen = {
        "personas": len(tokens),
        "lotes": len(resultados),
        "documentos_por_lote": a.documentos,
        "paginas_por_documento": a.paginas,
        "documentos_terminados": documentos,
        "documentos_fallidos": sum(r.fallidos for r in resultados),
        "lotes_con_errores": sum(bool(r.errores) or r.estado != "terminado" for r in resultados),
        "errores": sorted({e for r in resultados for e in r.errores}),
        "duracion_minutos": round(duracion / 60, 1),
        "documentos_por_minuto": round(documentos / duracion * 60, 1),
        "paginas_por_minuto": round(documentos * a.paginas / duracion * 60, 1),
        "envio_segundos_max": round(max((r.envio for r in resultados), default=0), 1),
        "lote_minutos_mediana": round(statistics.median(tiempos) / 60, 1) if tiempos else None,
        "lote_minutos_max": round(max(tiempos) / 60, 1) if tiempos else None,
    }
    print(json.dumps(resumen, ensure_ascii=False, indent=2))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(
                {"resumen": resumen, "lotes": [vars(r) for r in resultados]}, f, ensure_ascii=False, indent=2
            )
    sys.exit(1 if resumen["lotes_con_errores"] else 0)


if __name__ == "__main__":
    main()
