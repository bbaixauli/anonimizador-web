# anonimizador-web
Aplicación web de anonimización / pseudo-anonmización

## Desarrollo

Requiere [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run python -m evaluacion.corpus  # genera el corpus sintético
uv run python -m evaluacion.deteccion  # evalúa las reglas de detección
uv run pytest
```

Consulta el [plan general](https://github.com/bbaixauli/anonimizador-web/issues/45), el [corpus](evaluacion/corpus/README.md) y la [evaluación de la detección](evaluacion/deteccion/README.md).
