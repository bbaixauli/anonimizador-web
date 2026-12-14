"""Composición de un documento anotado en PDF, calculando la zona que ocupa cada anotación."""

import pymupdf

from .modelo import Celda, Documento

ANCHO, ALTO, MARGEN = 595, 842, 56
ESTILOS = {
    "titulo": (14, 12),
    "parrafo": (10.5, 8),
    "fila": (10, 4),
    "pie": (8, 6),
}  # cuerpo, espacio posterior
FUENTE = pymupdf.Font("helv")


def _lineas(texto: str, ancho: float, cuerpo: float) -> list[tuple[int, int]]:
    """Divide el texto por espacios en líneas (inicio, fin) que caben en el ancho."""
    lineas, inicio, corte = [], 0, None
    for i in [i for i, c in enumerate(texto) if c == " "] + [len(texto)]:
        if FUENTE.text_length(texto[inicio:i], cuerpo) > ancho and corte is not None:
            lineas.append((inicio, corte))
            inicio = corte + 1
        corte = i
    lineas.append((inicio, len(texto)))
    return lineas


def _cuad(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[round(x, 2), round(y, 2)] for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def _anotar(celda: Celda, ini: int, fin: int, x: float, base: float, cuerpo: float, pagina: int) -> None:
    for a in celda.anotaciones:
        i, f = max(a.inicio - celda.inicio, ini), min(a.fin - celda.inicio, fin)
        if i < f:
            x0 = x + FUENTE.text_length(celda.texto[ini:i], cuerpo)
            x1 = x + FUENTE.text_length(celda.texto[ini:f], cuerpo)
            a.zonas.append(
                {"pagina": pagina, "cuad": _cuad(x0, base - cuerpo * 0.95, x1, base + cuerpo * 0.28)}
            )


def componer(doc: Documento) -> pymupdf.Document:
    for a in doc.anotaciones:
        a.zonas.clear()
    pdf = pymupdf.open()
    pagina, y = pdf.new_page(width=ANCHO, height=ALTO), float(MARGEN)
    for bloque in doc.bloques:
        cuerpo, espacio = ESTILOS[bloque.estilo]
        alto_linea = cuerpo * 1.4
        ancho = (ANCHO - 2 * MARGEN) / len(bloque.celdas)
        celdas = [
            (c, MARGEN + n * ancho, _lineas(c.texto, ancho - 6, cuerpo)) for n, c in enumerate(bloque.celdas)
        ]
        for n in range(max(len(lineas) for _, _, lineas in celdas)):
            if y + alto_linea > ALTO - MARGEN:
                pagina, y = pdf.new_page(width=ANCHO, height=ALTO), float(MARGEN)
            base = y + cuerpo
            escritor = pymupdf.TextWriter(pagina.rect)
            for celda, x, lineas in celdas:
                if n < len(lineas) and (texto := celda.texto[slice(*lineas[n])]):
                    escritor.append((x, base), texto, font=FUENTE, fontsize=cuerpo)
                    _anotar(celda, *lineas[n], x, base, cuerpo, pagina.number)
            escritor.write_text(pagina)
            y += alto_linea
        y += espacio
    return pdf


def guardar(pdf: pymupdf.Document, ruta) -> None:
    """Guarda sin identificadores aleatorios para que el resultado sea reproducible."""
    pdf.save(ruta, garbage=3, deflate=True, no_new_id=True)
