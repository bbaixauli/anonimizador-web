"""Simulación de documentos escaneados con distinta calidad, giros y sellos."""

import io
import math
from dataclasses import dataclass

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont


@dataclass(frozen=True)
class Calidad:
    ppp: int
    giro: float = 0.0  # inclinación en grados
    cuarto: bool = False  # página escaneada girada 90 grados
    ruido: float = 0.0
    desenfoque: float = 0.0
    contraste: float = 1.0
    jpeg: int = 85
    sello: bool = False


CALIDADES = {
    "limpio": Calidad(ppp=300, jpeg=90),
    "inclinado": Calidad(ppp=200, giro=2.0, ruido=8),
    "girado": Calidad(ppp=200, cuarto=True, ruido=5),
    "sello": Calidad(ppp=200, giro=-0.8, ruido=6, sello=True),
    "malo": Calidad(ppp=120, giro=-1.5, ruido=18, desenfoque=0.6, contraste=0.6, jpeg=40),
}


def _sellar(img: Image.Image, centro: tuple[float, float], radio: float) -> Image.Image:
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    tinta = (40, 60, 170, 120)
    x, y = centro
    for r in (radio, radio * 0.8):
        d.ellipse((x - r, y - r, x + r, y + r), outline=tinta, width=max(2, int(radio * 0.05)))
    d.text(
        (x, y),
        "REGISTRO\nENTRADA",
        fill=tinta,
        font=ImageFont.load_default(radio * 0.26),
        anchor="mm",
        align="center",
    )
    return Image.alpha_composite(img.convert("RGBA"), capa).convert("RGB")


def _transformar(punto, matriz):
    (a, b, c), (d, e, f) = matriz
    x, y = punto
    return [round(a * x + b * y + c, 2), round(d * x + e * y + f, 2)]


def escanear(pdf: pymupdf.Document, anotaciones: list[dict], calidad: Calidad, rng: np.random.Generator):
    """Devuelve el PDF formado solo por imágenes y las anotaciones con las zonas transformadas."""
    salida, matrices = pymupdf.open(), []
    for pagina in pdf:
        pix = pagina.get_pixmap(dpi=calidad.ppp)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        ancho, alto = pagina.rect.width, pagina.rect.height
        escala = calidad.ppp / 72
        if calidad.sello:
            # El sello cae sobre el primer dato de la página, para que el solape sea relevante.
            zonas = [z for a in anotaciones for z in a["zonas"] if z["pagina"] == pagina.number]
            x, y = zonas[0]["cuad"][2] if zonas else (ancho / 2, alto / 2)
            img = _sellar(img, (x * escala, y * escala), 45 * escala)
        ang = math.radians(calidad.giro)  # positivo: sentido antihorario, como en Pillow
        cos, sen, cx, cy = math.cos(ang), math.sin(ang), ancho / 2, alto / 2
        matriz = [[cos, sen, cx - cos * cx - sen * cy], [-sen, cos, cy + sen * cx - cos * cy]]
        if calidad.giro:
            img = img.rotate(calidad.giro, resample=Image.Resampling.BICUBIC, fillcolor="white")
        if calidad.cuarto:
            img = img.transpose(Image.Transpose.ROTATE_90)
            matriz = [[0, 1, 0], [-1, 0, ancho]]
            ancho, alto = alto, ancho
        if calidad.desenfoque:
            img = img.filter(ImageFilter.GaussianBlur(calidad.desenfoque))
        px = np.asarray(img.convert("L"), dtype=np.float32)
        px = 255 - (255 - px) * calidad.contraste
        px = px + rng.normal(0, calidad.ruido, px.shape)
        buffer = io.BytesIO()
        Image.fromarray(px.clip(0, 255).astype(np.uint8)).save(
            buffer, "JPEG", quality=calidad.jpeg, dpi=(calidad.ppp,) * 2
        )
        nueva = salida.new_page(width=ancho, height=alto)
        nueva.insert_image(nueva.rect, stream=buffer.getvalue())
        matrices.append(matriz)
    transformadas = [
        a | {"zonas": [{"pagina": z["pagina"], "cuad": [_transformar(p, matrices[z["pagina"]]) for p in z["cuad"]]}
                       for z in a["zonas"]]}
        for a in anotaciones
    ]  # fmt: skip
    return salida, transformadas
