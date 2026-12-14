"""Lectura de una página con Tesseract, corrigiendo antes su giro, inclinación y tamaño."""

import csv
import io
import math
import os
import re
import subprocess
from dataclasses import dataclass, field, replace

import numpy as np
from PIL import Image

from evaluacion.limpieza.buscar import Unidad, comprobar_ocr

PPP_OCR = 300


@dataclass(frozen=True)
class Palabra(Unidad):
    confianza: float = 0.0  # de 0 a 100


@dataclass
class Lectura:
    palabras: list[Palabra] = field(default_factory=list)

    @property
    def confianza(self) -> float:
        """Media ponderada por longitud: una mota leída como signo no debe pesar como una palabra."""
        pesos = [len(p.texto) for p in self.palabras]
        return sum(p.confianza * n for p, n in zip(self.palabras, pesos, strict=True)) / max(sum(pesos), 1)


def _tesseract(img: Image.Image, *opciones: str) -> str:
    comprobar_ocr()
    b = io.BytesIO()
    img.save(b, "PNG")
    r = subprocess.run(
        ["tesseract", "stdin", "stdout", *opciones],
        input=b.getvalue(), capture_output=True, check=True, env=os.environ | {"OMP_THREAD_LIMIT": "1"},
    )  # fmt: skip
    return r.stdout.decode()


def leer(img: Image.Image, modo: int = 3) -> Lectura:
    """Palabras con su caja, en píxeles de la imagen recibida."""
    palabras = []
    tabla = _tesseract(img, "-l", "spa", "--psm", str(modo), "tsv")
    for f in csv.DictReader(io.StringIO(tabla), delimiter="\t", quoting=csv.QUOTE_NONE):
        if f["level"] == "5" and (f["text"] or "").strip():
            x, y, w, h = (int(f[k]) for k in ("left", "top", "width", "height"))
            cuad = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
            linea = int(f["block_num"]) * 10_000 + int(f["par_num"]) * 100 + int(f["line_num"])
            palabras.append(Palabra(f["text"], cuad, linea, confianza=float(f["conf"])))
    return Lectura(palabras)


# --- Corrección de la imagen


def _orientacion(img: Image.Image) -> int:
    """Cuartos de vuelta, en sentido antihorario, necesarios para poner la página derecha."""
    try:
        salida = _tesseract(img, "--psm", "0", "-l", "osd")
    except subprocess.CalledProcessError:
        return 0  # muy poco texto para decidir
    giro = re.search(r"Rotate: (\d+)", salida)
    seguridad = re.search(r"Orientation confidence: ([\d.]+)", salida)
    if not giro or not seguridad or float(seguridad[1]) < 2:
        return 0
    return (-int(giro[1]) // 90) % 4  # Tesseract indica el giro en sentido horario


def _inclinacion(img: Image.Image, maxima: float = 5.0) -> float:
    """Ángulo que, al corregirlo, separa mejor las líneas de texto de los espacios entre ellas."""
    escala = 1000 / max(img.size)
    peq = img.convert("L").resize((round(img.width * escala), round(img.height * escala)))
    px = np.asarray(peq, float)
    tinta = Image.fromarray(((np.median(px) - px).clip(0)).astype(np.uint8))

    def nitidez(a: float) -> float:
        filas = np.asarray(tinta.rotate(a, resample=Image.Resampling.BILINEAR), float).sum(1)
        return float((np.diff(filas) ** 2).sum())

    mejor = max(np.arange(-maxima, maxima + 0.1, 0.5), key=nitidez)
    mejor = max(np.arange(mejor - 0.4, mejor + 0.41, 0.1), key=nitidez)
    return round(float(mejor), 1)


@dataclass
class Corregida:
    """Imagen enderezada y matriz 2x3 que lleva sus píxeles a los de la imagen original."""

    img: Image.Image
    matriz: np.ndarray
    cuartos: int = 0
    inclinacion: float = 0.0

    def al_original(self, p: tuple[float, float]) -> tuple[float, float]:
        x, y = self.matriz @ (*p, 1)
        return float(x), float(y)


def corregir(img: Image.Image, ppp: float) -> Corregida:
    """Endereza la página y la amplía hasta la resolución para la que está entrenado Tesseract."""
    original = img
    cuartos = _orientacion(img)
    ancho, alto = original.size
    if cuartos:
        giros = [None, Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270]
        img = img.transpose(giros[cuartos])
    # Coordenadas de la imagen girada -> original.
    m = np.array({
        0: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        1: [[0, -1, ancho], [1, 0, 0], [0, 0, 1]],
        2: [[-1, 0, ancho], [0, -1, alto], [0, 0, 1]],
        3: [[0, 1, 0], [-1, 0, alto], [0, 0, 1]],
    }[cuartos], float)  # fmt: skip
    angulo = _inclinacion(img)
    if angulo:
        img = img.rotate(angulo, resample=Image.Resampling.BICUBIC, fillcolor=int(np.median(np.asarray(img))))
        r, cx, cy = math.radians(angulo), img.width / 2, img.height / 2
        c, s = math.cos(r), math.sin(r)
        m = m @ np.array([[c, -s, cx - c * cx + s * cy], [s, c, cy - s * cx - c * cy], [0, 0, 1]])
    escala = PPP_OCR / ppp
    if escala > 1.1:
        tamano = (round(img.width * escala), round(img.height * escala))
        m = m @ np.diag([img.width / tamano[0], img.height / tamano[1], 1])
        img = img.resize(tamano, Image.Resampling.LANCZOS)
    return Corregida(img, m[:2], cuartos, angulo)


def llevar_al_original(palabras: list, corregida: Corregida) -> list:
    return [replace(p, cuad=tuple(corregida.al_original(q) for q in p.cuad)) for p in palabras]
