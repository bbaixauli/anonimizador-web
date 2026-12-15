"""Lectura de las zonas de una página que no tienen texto utilizable.

`reconocer` se ejecuta en el proceso aislado (ver `motor.aislado`): renderiza las zonas, endereza la
imagen y la lee con el proveedor elegido. Las palabras vuelven en coordenadas de la página sin girar,
las mismas que usa `motor.extraccion`, para tacharlas igual que el texto.

Un proveedor solo tiene que leer una imagen y devolver palabras con su caja en píxeles y su confianza:
ver `Proveedor` y `PROVEEDORES`.
"""

import csv
import io
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from PIL import Image, ImageOps

# Diferencia mínima entre los tonos más oscuros y los más claros para no ajustar el contraste.
CONTRASTE_MINIMO = 160
# Valenciano: los datos de catalán.
IDIOMAS = ("spa", "cat", "glg", "eus", "eng")


class SinOCR(Exception):
    """Falta el programa o los datos de castellano: sin ellos se leen mal los nombres y quedan datos."""


@dataclass(frozen=True)
class Palabra:
    texto: str
    caja: tuple[float, float, float, float]  # en píxeles de la imagen que se ha leído
    confianza: float  # de 0 a 100
    linea: int  # palabras con el mismo número están en la misma línea


class Proveedor(Protocol):
    def leer(self, imagen: Image.Image, idiomas: tuple[str, ...], modo: int = 3) -> list[Palabra]:
        """`modo`: 3 para páginas; 11 para texto disperso (sellos, recortes de imágenes)."""
        ...

    def orientacion(self, imagen: Image.Image) -> int:
        """Cuartos de vuelta, en sentido antihorario, para poner la página derecha."""
        ...


class Tesseract:
    def __init__(self):
        if not shutil.which("tesseract"):
            raise SinOCR
        salida = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, check=True)
        self.disponibles = set(salida.stdout.split()[1:])
        if "spa" not in self.disponibles:
            raise SinOCR

    @staticmethod
    def _ejecutar(imagen: Image.Image, *opciones: str) -> str:
        datos = io.BytesIO()
        imagen.save(datos, "PNG")
        r = subprocess.run(
            ["tesseract", "stdin", "stdout", *opciones],
            input=datos.getvalue(),
            capture_output=True,
            check=True,
            env={"OMP_THREAD_LIMIT": "1", "PATH": "/usr/bin:/bin:/usr/local/bin"},
        )
        return r.stdout.decode()

    def leer(self, imagen, idiomas, modo=3):
        idiomas = [i for i in idiomas if i in self.disponibles] or ["spa"]
        tabla = self._ejecutar(imagen, "-l", "+".join(idiomas), "--psm", str(modo), "tsv")
        palabras = []
        for f in csv.DictReader(io.StringIO(tabla), delimiter="\t", quoting=csv.QUOTE_NONE):
            if f["level"] == "5" and (f["text"] or "").strip():
                x, y, w, h = (int(f[k]) for k in ("left", "top", "width", "height"))
                linea = int(f["block_num"]) * 10_000 + int(f["par_num"]) * 100 + int(f["line_num"])
                palabras.append(Palabra(f["text"].strip(), (x, y, x + w, y + h), float(f["conf"]), linea))
        return palabras

    def orientacion(self, imagen):
        if "osd" not in self.disponibles:
            return 0
        try:
            salida = self._ejecutar(imagen, "--psm", "0", "-l", "osd")
        except subprocess.CalledProcessError:
            return 0  # muy poco texto para decidir
        giro = re.search(r"Rotate: (\d+)", salida)
        seguridad = re.search(r"Orientation confidence: ([\d.]+)", salida)
        if not giro or not seguridad or float(seguridad[1]) < 2:
            return 0
        return (-int(giro[1]) // 90) % 4  # Tesseract indica el giro en sentido horario


PROVEEDORES: dict[str, type] = {"tesseract": Tesseract}


# --- Corrección de la imagen


def _inclinacion(img: Image.Image, maxima: float = 5.0) -> float:
    """Ángulo que, al corregirlo, separa mejor las líneas de texto de los espacios entre ellas."""
    escala = 1000 / max(img.size)
    peq = img.resize((max(1, round(img.width * escala)), max(1, round(img.height * escala))))
    px = np.asarray(peq, float)
    tinta = Image.fromarray(((np.median(px) - px).clip(0)).astype(np.uint8))

    def nitidez(a: float) -> float:
        filas = np.asarray(tinta.rotate(a, resample=Image.Resampling.BILINEAR), float).sum(1)
        return float((np.diff(filas) ** 2).sum())

    # Ante un empate, como en una zona sin texto, gana el ángulo más pequeño: mejor no girar.
    mejor = max(sorted(np.arange(-maxima, maxima + 0.1, 0.5), key=abs), key=nitidez)
    mejor = max(sorted(np.arange(mejor - 0.4, mejor + 0.41, 0.1), key=lambda a: abs(a - mejor)), key=nitidez)
    return round(float(mejor), 1)


@dataclass
class Corregida:
    """Imagen enderezada y matriz 2x3 que lleva sus píxeles a los de la imagen original."""

    img: Image.Image
    matriz: np.ndarray
    cuartos: int = 0
    inclinacion: float = 0.0

    def al_original(self, x: float, y: float) -> tuple[float, float]:
        a, b = self.matriz @ (x, y, 1)
        return float(a), float(b)


def corregir(img: Image.Image, proveedor, escala: float = 1.0) -> Corregida:
    """Pasa a grises, corrige el giro y la inclinación, ajusta el contraste y amplía la imagen `escala` veces."""
    img = img.convert("L")
    ancho, alto = img.size
    cuartos = proveedor.orientacion(img)
    if cuartos:
        giros = [None, Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270]
        img = img.transpose(giros[cuartos])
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
    # Solo si está desvaída: en una imagen con buen contraste, estirarlo empeora la lectura.
    oscuro, claro = np.percentile(np.asarray(img), [1, 99])
    if claro - oscuro < CONTRASTE_MINIMO:
        img = ImageOps.autocontrast(img, cutoff=1)
    if escala > 1.05:
        # Se amplía al final, con LANCZOS: MuPDF y la rotación amplían peor.
        tamano = (round(img.width * escala), round(img.height * escala))
        m = m @ np.diag([img.width / tamano[0], img.height / tamano[1], 1])
        img = img.resize(tamano, Image.Resampling.LANCZOS)
    return Corregida(img, m[:2], cuartos, angulo)


# --- Página


def _confianza(palabras: list[Palabra]) -> float | None:
    """Media ponderada por longitud: una mota leída como signo no debe pesar como una palabra."""
    pesos = [len(p.texto) for p in palabras]
    if not sum(pesos):
        return None
    return round(sum(p.confianza * n for p, n in zip(palabras, pesos, strict=True)) / sum(pesos), 1)


def _resolucion_nativa(pagina, clip) -> float | None:
    """Puntos por pulgada de la imagen que más ocupa la zona."""
    mejor, ppp = 0.0, None
    for info in pagina.get_image_info():
        caja = info["bbox"]
        comun = (min(caja[2], clip.x1) - max(caja[0], clip.x0)) * (
            min(caja[3], clip.y1) - max(caja[1], clip.y0)
        )
        ancho = caja[2] - caja[0]
        if comun > mejor and ancho > 0 and info["width"]:
            mejor, ppp = comun, info["width"] / (ancho / 72)
    return ppp


def a_pagina(zona: dict, caja) -> tuple[float, float, float, float]:
    """Lleva una caja en píxeles de la imagen enderezada a puntos de la página sin girar."""
    m = np.array(zona["matriz"])
    esquinas = [m @ (x, y, 1) for x in (caja[0], caja[2]) for y in (caja[1], caja[3])]
    xs, ys = [e[0] for e in esquinas], [e[1] for e in esquinas]
    x0, y0, escala = zona["clip"][0], zona["clip"][1], zona["escala"]
    return (
        round(x0 + min(xs) * escala, 2), round(y0 + min(ys) * escala, 2),
        round(x0 + max(xs) * escala, 2), round(y0 + max(ys) * escala, 2),
    )  # fmt: skip


def _png(img: Image.Image, lado: int) -> str:
    """La imagen reducida a `lado` píxeles como mucho, como URL `data:` para enviarla a un modelo."""
    import base64

    if max(img.size) > lado:
        f = lado / max(img.size)
        img = img.resize((round(img.width * f), round(img.height * f)), Image.Resampling.LANCZOS)
    datos = io.BytesIO()
    img.save(datos, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(datos.getvalue()).decode()


def reconocer(
    datos: bytes,
    *,
    pagina: int,
    zonas: list,
    idiomas: list[str],
    resolucion: int = 300,
    proveedor="tesseract",
    imagen: int = 0,
) -> dict:
    """Lee las zonas de una página. Devuelve las palabras, cada una como
    `[texto, x0, y0, x1, y1, confianza, línea]` en puntos de la página sin girar, y la confianza media.

    Con `imagen`, devuelve además en `zonas`, por cada zona, la imagen enderezada (con ese lado máximo),
    sus palabras en píxeles y lo necesario para llevarlas a la página con `a_pagina`.
    """
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    lector = PROVEEDORES[proveedor]()
    palabras, todas, lineas, leidas_zonas = [], [], 0, []
    with pymupdf.open(stream=datos, filetype="pdf") as doc:
        p = doc[pagina]
        p.set_rotation(0)  # se renderiza sin girar: la orientación la corrige el OCR
        for zona in zonas:
            clip = pymupdf.Rect(zona) & p.rect
            if clip.is_empty:
                continue
            # Se renderiza a la resolución de la imagen escaneada, sin pasar de la de lectura.
            ppp = round(min(resolucion, _resolucion_nativa(p, clip) or resolucion))
            pix = p.get_pixmap(dpi=ppp, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
            img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            corregida = corregir(img, lector, resolucion / ppp)
            leidas = lector.leer(corregida.img, tuple(idiomas))
            todas += leidas
            info = {"clip": list(clip), "escala": 72 / ppp, "matriz": corregida.matriz.tolist()}
            numeros: dict[int, int] = {}
            for w in leidas:
                if w.linea not in numeros:
                    lineas += 1
                    numeros[w.linea] = lineas
                palabras.append([w.texto, *a_pagina(info, w.caja), w.confianza, numeros[w.linea]])
            if imagen:
                info |= {
                    "imagen": _png(corregida.img, imagen),
                    "palabras": [[w.texto, *w.caja] for w in leidas],
                }
                leidas_zonas.append(info)
    salida = {"pagina": pagina, "palabras": palabras, "confianza": _confianza(todas)}
    if imagen:
        salida["zonas"] = leidas_zonas
    return salida
