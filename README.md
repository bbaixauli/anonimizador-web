# anonimizador-web
Aplicación web de anonimización / pseudo-anonmización

## Desarrollo

Requiere [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run python -m evaluacion.corpus  # genera el corpus sintético
uv run pytest
```

Consulta el [plan general](https://github.com/bbaixauli/anonimizador-web/issues/45) y la [documentación del corpus](evaluacion/corpus/README.md).
