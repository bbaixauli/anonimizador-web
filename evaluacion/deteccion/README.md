# Evaluación de la detección

Compara tres estrategias sobre el [corpus sintético](../corpus/README.md): solo reglas, solo LLM y ambos.

## Uso

```sh
uv run python -m evaluacion.corpus
uv run python -m evaluacion.deteccion            # solo reglas, sin conexión

export LITELLM_BASE_URL=https://litellm.example.org/v1
export LITELLM_API_KEY=...                       # no la guardes en el repositorio
uv run python -m evaluacion.deteccion --listar-modelos

# Prueba rápida: un solo caso
uv run python -m evaluacion.deteccion --modelos MODELO --limite 1 --informe /tmp/prueba.md

# 1. Comparar modelos
uv run python -m evaluacion.deteccion --modelos MODELO_A,MODELO_B

# 2. Con el mejor modelo, comparar fragmentos y solapes
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos 1500,3000,6000 --solapes 0,200,400
```

Se prueba cada combinación de modelo, fragmento y solape, así que el tiempo se multiplica. El informe queda en `docs/evaluacion-deteccion.md` y se sobrescribe en cada ejecución; los datos en bruto se conservan en `resultados/`, fuera de Git.

Para una muestra mayor, genera más variantes con otra semilla: `uv run python -m evaluacion.corpus --variantes 10 --semilla 2`.

## Opciones útiles

| Situación | Opción |
|---|---|
| El modelo no admite `temperature` | `--parametros '{}'` |
| «Respuesta cortada por longitud» | `--parametros '{"temperature": 0, "max_tokens": 8000}'` o fragmentos menores |
| El servidor acepta el esquema JSON pero devuelve respuestas no válidas | `--formato json_object` o `--formato texto` |
| Errores 429 o tiempos de espera | `--concurrencia 1` o `--espera 600` |
| Pedir al modelo solo lo que depende del contexto | `--infotipos-llm contexto` |

Con `--formato auto` se prueba primero un esquema JSON y, si el servidor lo rechaza, formatos más simples.

## Criterios

- Los documentos se unen de cinco en cinco para que el tamaño del fragmento influya. Se cambia con `--agrupar`.
- Si un fragmento falla tras los reintentos, falla el caso completo y cuenta como nada detectado. La aplicación tampoco entregará resultados parciales.
- Al combinar, se unen las detecciones de ambos. Una regla solo sustituye a una detección del LLM si cubre todo su texto.

**No lo uses todavía con documentos reales:** el informe y los datos en bruto incluyen los valores no detectados.
