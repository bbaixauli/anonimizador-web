"""Normalización y búsqueda de valores en texto extraído o leído por OCR."""

import csv
import io
import math
import os
import re
import shutil
import subprocess
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache

import numpy as np
from PIL import Image


def normalizar(texto: str) -> str:
    """Solo letras y cifras, sin tildes ni mayúsculas: iguala las variantes de formato de un mismo dato."""
    base = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in base if c.isalnum()).casefold()


@dataclass(frozen=True)
class Unidad:
    """Texto indivisible con su posición: un carácter del PDF o una palabra del OCR."""

    texto: str
    cuad: tuple  # cuatro puntos (x, y)
    linea: int = 0
    pagina: int = 0


def buscar(unidades: list[Unidad], valor: str) -> list[list[Unidad]]:
    """Apariciones del valor, ignorando formato y separación. No exige límites de palabra.

    Encontrar «Ana» dentro de «Anabel» elimina de más; no encontrarlo podría dejar un dato.
    """
    objetivo = normalizar(valor)
    if not objetivo:
        return []
    texto, origen = "", []
    for n, u in enumerate(unidades):
        limpio = normalizar(u.texto)
        texto += limpio
        origen += [n] * len(limpio)
    halladas, i = [], -1
    while (i := texto.find(objetivo, i + 1)) >= 0:
        a, b = origen[i], origen[i + len(objetivo) - 1]
        # Los signos iniciales y finales del valor («+34», «S.L.») también forman parte de él.
        antes, despues = re.match(r"[\W_]*", valor.strip())[0], re.search(r"[\W_]*$", valor.strip())[0]
        for signo in reversed(antes):
            a -= a > 0 and unidades[a - 1].texto == signo
        for signo in despues:
            b += b + 1 < len(unidades) and unidades[b + 1].texto == signo
        halladas.append(unidades[a : b + 1])
    return halladas


@dataclass
class _Palabra:
    texto: str
    unidades: list[Unidad]
    linea: int
    inicio_celda: tuple = ()  # esquina del primer texto contiguo a su izquierda

    def _trozos(self) -> list[str]:
        """«(Ana» y «Titular:Ana» acaban en «Ana», pero «Matrícula» no acaba en «a»."""
        return [normalizar(t) for t in re.findall(r"[^\W_]+", "".join(u.texto for u in self.unidades))]

    def acaba_en(self, parte: str) -> bool:
        t = self._trozos()
        return any("".join(t[i:]) == parte for i in range(len(t)))

    def empieza_por(self, parte: str) -> bool:
        t = self._trozos()
        return any("".join(t[:i]) == parte for i in range(1, len(t) + 1))


def _palabras(unidades: list[Unidad]) -> list[_Palabra]:
    """Agrupa las unidades en palabras, separadas por espacios, huecos o cambios de línea."""
    palabras: list[_Palabra] = []
    previa, celda, separada = None, (), True
    for u in unidades:
        # El hueco se mide también desde los espacios: un espacio ancho no separa celdas.
        alto = math.dist(u.cuad[0], u.cuad[3]) or 1
        misma = previa is not None and previa.linea == u.linea
        hueco = math.dist(previa.cuad[1], u.cuad[0]) if misma else math.inf
        # Las palabras del OCR no incluyen los espacios y su caja se ciñe a las letras.
        limite = (1.2 if len(u.texto) > 1 or (previa and len(previa.texto) > 1) else 0.35) * alto
        previa = u
        if not u.texto.strip():
            separada = True
            if hueco > limite:
                celda = u.cuad[0]
            continue
        if hueco > limite:
            celda = u.cuad[0]
        if separada or hueco > 0.1 * alto or len(u.texto) > 1:
            palabras.append(_Palabra("", [], u.linea, celda))
        palabras[-1].texto += normalizar(u.texto)
        palabras[-1].unidades.append(u)
        separada = False
    return [p for p in palabras if p.texto]


def _recortar(unidades: list[Unidad], parte: str) -> list[Unidad]:
    """Primeras unidades que bastan para cubrir la parte: deja fuera las comas y paréntesis que la siguen."""
    suma = 0
    for i, u in enumerate(unidades, 1):
        suma += len(normalizar(u.texto))
        if suma >= len(parte):
            return unidades[:i]
    return unidades


def buscar_en_columnas(unidades: list[Unidad], valor: str) -> list[list[Unidad]]:
    """Valores partidos entre líneas de una misma columna.

    En una tabla, entre las dos mitades del valor se extrae el texto de las demás celdas de la fila, por lo
    que la búsqueda en orden de lectura no los encuentra.
    """
    partes = [p for p in map(normalizar, valor.split()) if p]
    if len(partes) < 2:
        return []
    palabras = _palabras(unidades)
    limites: dict[int, tuple[float, float]] = {}  # primera y última altura con texto de cada página
    for p in palabras:
        y, n = p.unidades[0].cuad[0][1], p.unidades[0].pagina
        a, b = limites.get(n, (y, y))
        limites[n] = (min(a, y), max(b, y))

    def debajo(a: _Palabra, b: _Palabra) -> bool:
        """La palabra `b` está en la línea siguiente, dentro de la columna de `a`."""
        (x0, y0), (x1, y1), _, (x3, y3) = a.unidades[0].cuad
        largo, alto = math.dist((x0, y0), (x1, y1)) or 1, math.dist((x0, y0), (x3, y3)) or 1
        ux, uy = (x1 - x0) / largo, (y1 - y0) / largo

        def ejes(p):
            return p[0] * ux + p[1] * uy, -p[0] * uy + p[1] * ux

        izquierda, arriba = ejes(b.unidades[0].cuad[0])
        derecha = ejes(a.unidades[-1].cuad[1])[0]
        if not ejes(a.inicio_celda)[0] - alto < izquierda < derecha:
            return False
        pag_a, pag_b = a.unidades[0].pagina, b.unidades[0].pagina
        if pag_a != pag_b:
            # Continúa en la página siguiente: entre medias puede haber pie y encabezado.
            return (
                pag_b == pag_a + 1
                and y0 > limites[pag_a][1] - 10 * alto
                and b.unidades[0].cuad[0][1] < limites[pag_b][0] + 10 * alto
            )
        bajada = arriba - ejes(a.unidades[0].cuad[0])[1]
        return 0.3 * alto < bajada < 1.8 * alto

    def seguir(n: int, k: int) -> list[Unidad] | None:
        """Resto del valor, desde la parte `k`, a continuación de la palabra `n` o debajo de ella."""
        if k == len(partes):
            return []
        for m, p in enumerate(palabras):
            encaja = p.empieza_por(partes[k]) if k == len(partes) - 1 else p.texto == partes[k]
            if encaja and ((m == n + 1 and p.linea == palabras[n].linea) or debajo(palabras[n], p)):
                resto = seguir(m, k + 1)
                if resto is not None:
                    return (_recortar(p.unidades, partes[k]) if k == len(partes) - 1 else p.unidades) + resto
        return None

    halladas = []
    for n, p in enumerate(palabras):
        if p.acaba_en(partes[0]) and (resto := seguir(n, 1)) is not None:
            halladas.append(_recortar(p.unidades[::-1], partes[0])[::-1] + resto)
    return halladas


@cache
def comprobar_ocr() -> None:
    """Exige los datos de español: con los de inglés se leen mal los nombres y quedan datos sin borrar."""
    if not shutil.which("tesseract"):
        raise RuntimeError("falta Tesseract")
    salida = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, check=True).stdout
    if "spa" not in salida.split():
        raise RuntimeError("faltan los datos de español de Tesseract (spa.traineddata)")


def ocr(img: Image.Image, modo: int = 3) -> list[Unidad]:
    """Palabras de la imagen con su caja en píxeles."""
    comprobar_ocr()
    buffer = io.BytesIO()
    img.convert("RGB").save(buffer, "PNG")
    orden = ["tesseract", "stdin", "stdout", "-l", "spa", "--psm", str(modo), "tsv"]
    r = subprocess.run(
        orden,
        input=buffer.getvalue(),
        capture_output=True,
        check=True,
        env=os.environ | {"OMP_THREAD_LIMIT": "1"},
    )
    palabras = []
    for f in csv.DictReader(io.StringIO(r.stdout.decode()), delimiter="\t", quoting=csv.QUOTE_NONE):
        if f["level"] == "5" and (f["text"] or "").strip():
            x, y, w, h = (int(f[k]) for k in ("left", "top", "width", "height"))
            cuad = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
            palabras.append(Unidad(f["text"], cuad, int(f["block_num"]) * 10000 + int(f["line_num"])))
    return palabras


def contiene(texto: str, valores: Iterable[str], *, binario: bool = False) -> set[str]:
    """Valores presentes en el texto.

    En datos binarios, los valores cortos aparecen por azar al descartar los signos: se buscan literalmente.
    """
    limpio, literal = normalizar(texto), texto.casefold()
    return {
        v
        for v in valores
        if (n := normalizar(v)) and (n in limpio if not binario or len(n) >= 8 else v.casefold() in literal)
    }


def buscar_aproximado(unidades: list[Unidad], valor: str, errores: int | None = None) -> list[list[Unidad]]:
    """Apariciones con unas pocas letras distintas, añadidas o perdidas: compensa los errores del OCR.

    Por defecto admite un error, o dos a partir de 16 letras. Los valores de menos de seis exigen coincidencia.
    """
    objetivo = normalizar(valor)
    k = 1 + (len(objetivo) >= 16) if errores is None else errores
    if len(objetivo) < 6:
        k = 0
    texto, origen = "", []
    for n, u in enumerate(unidades):
        limpio = normalizar(u.texto)
        texto += limpio
        origen += [n] * len(limpio)
    if not objetivo or not texto:
        return []
    letras = np.array([ord(c) for c in texto])
    indices = np.arange(len(texto) + 1)

    def distancias(patron: str, codigos: np.ndarray) -> np.ndarray:
        """Errores mínimos de una aparición del patrón que acabe en cada posición."""
        n = len(codigos)
        fila = np.zeros(n + 1, int)
        for i, c in enumerate(patron, 1):
            nueva = np.empty(n + 1, int)
            nueva[0] = i
            nueva[1:] = np.minimum(fila[:-1] + (codigos != ord(c)), fila[1:] + 1)
            fila = np.minimum.accumulate(nueva - indices[: n + 1]) + indices[: n + 1]
        return fila

    finales = distancias(objetivo, letras)
    halladas, ultimo = [], -1
    for fin in np.nonzero(finales <= k)[0]:
        vecinos = finales[fin : fin + k + 1]
        if fin <= ultimo or finales[fin] > vecinos.min():
            continue  # hay un final mejor un poco más adelante
        desde = max(0, fin - len(objetivo) - k)
        inversa = distancias(objetivo[::-1], letras[desde:fin][::-1])
        largo = int(np.argmin(inversa[len(objetivo) - k :])) + len(objetivo) - k
        inicio = max(desde, fin - largo)
        halladas.append(unidades[origen[inicio] : origen[fin - 1] + 1])
        ultimo = fin + len(objetivo) // 2
    return halladas
