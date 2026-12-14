# Prueba de limpieza de PDF

Comprueba si se pueden eliminar los datos de todos los elementos de un PDF. Los resultados están en [docs/evaluacion-limpieza.md](../../docs/evaluacion-limpieza.md).

Requiere Tesseract con los datos de español (`tesseract-data-spa` en Arch, `tesseract-ocr-spa` en Debian). Si están en otro directorio, indícalo con `TESSDATA_PREFIX`.

```sh
uv run python -m evaluacion.corpus
uv run python -m evaluacion.limpieza   # actualiza el informe
```

| Fichero | Contenido |
|---|---|
| `limpieza.py` | Proceso propuesto y modo seguro |
| `inspector.py` | Búsqueda de fugas en el resultado |
| `buscar.py` | Comparación de valores y OCR |
| `informe.md` | Plantilla del informe |

Es una prueba técnica: el código definitivo se hará en las issues #23 a #29.
