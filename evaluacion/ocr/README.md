# Evaluación del OCR

Compara Tesseract, un modelo con visión y la combinación de ambos en los documentos escaneados del [corpus](../corpus/README.md). Los resultados están en [docs/evaluacion-ocr.md](../../docs/evaluacion-ocr.md).

Requiere Tesseract con los datos de español y de orientación (`spa` y `osd`).

```sh
uv run python -m evaluacion.corpus
uv run python -m evaluacion.ocr                  # solo Tesseract, sin conexión

export LITELLM_BASE_URL=https://litellm.example.org/v1
export LITELLM_API_KEY=...                       # no la guardes en el repositorio
uv run python -m evaluacion.ocr --listar-modelos

# Prueba rápida: dos páginas
uv run python -m evaluacion.ocr --modelos MODELO --limite 2 --informe /tmp/ocr.md

# Comparación completa
uv run python -m evaluacion.ocr --modelos MODELO_A,MODELO_B
```

El informe se sobrescribe en cada ejecución.

| Situación | Opción |
|---|---|
| El modelo no admite `temperature` | `--parametros '{}'` |
| «Respuesta cortada por longitud» | `--parametros '{"temperature": 0, "max_tokens": 8000}'` |
| El servidor rechaza el esquema JSON (HTTP 400) | `--sin-esquema` |
| Errores 429 o tiempos de espera | `--concurrencia 1` o `--espera 600` |
| La letra pequeña se lee mal, o la imagen es demasiado grande | `--lado 3000` o `--lado 1500` |

## Qué mirar en el resultado

- **«Tesseract + modelo»** frente a «Tesseract, página corregida»: es la mejora real.
- **Palabras de más:** si el modelo añade muchas, inventa o corrige texto.
- **Datos dentro de su caja:** si es bajo, confirma que sus coordenadas no sirven para borrar.
- **Líneas sin situar:** texto del modelo que Tesseract no vio, o que no existe.

| Fichero | Contenido |
|---|---|
| `pagina.py` | Corrección de la página y lectura con Tesseract |
| `vision.py` | Cliente del modelo con visión |
| `combinar.py` | Posición del texto del modelo |
| `medidas.py` | Comparación con las anotaciones |
