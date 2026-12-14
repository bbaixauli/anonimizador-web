# Corpus sintético de evaluación

Documentos administrativos ficticios con los datos personales anotados. Sirve para medir la detección y para comprobar que los resultados no conservan datos ocultos.

```sh
uv run python -m evaluacion.corpus                 # genera en evaluacion/corpus/salida
uv run python -m evaluacion.corpus --variantes 10  # más documentos por tipo
uv run pytest                                      # comprueba el corpus
```

El corpus no se guarda en Git. Con la misma semilla y las mismas versiones de `uv.lock` se obtienen los mismos ficheros, salvo `trampa/firma_digital.pdf`, cuya clave cambia en cada ejecución. El contenido visible de ese PDF sí es estable.

## Contenido

| Carpeta | Contenido |
|---|---|
| `textos/` | Texto de cada documento |
| `pdf/` | PDF textuales: resolución, solicitud, nómina, contrato e informe |
| `escaneados/` | La primera variante de cada tipo, solo como imagen: limpio, inclinado, girado 90°, con sello y de mala calidad |
| `trampa/` | PDF con el dato visible y repetido en un elemento oculto |
| `indice.json` | Lista de documentos y trampas |

## Anotaciones

Cada PDF de `pdf/` y `escaneados/` tiene un JSON con el mismo nombre. Cada anotación incluye:

- `infotipo` y `valor`.
- `clase`: `positivo` (se debe detectar), `negativo` (parece un dato y no lo es) u `opcional` (no cuenta como acierto ni como error).
- `motivo`: por qué es negativo u opcional.
- `inicio` y `fin`: posición en el fichero de `textos/`, en caracteres.
- `zonas`: página, empezando en 0, y las cuatro esquinas en puntos PDF, con el origen arriba a la izquierda. Un dato partido en varias líneas tiene varias zonas.

Criterios:

- El tratamiento (`D.`, `Sra.`) forma parte de la persona.
- Domicilio, código postal y municipio se anotan por separado.
- El NIF de una persona física se anota como `DNI`; el de una entidad, como `CIF`.
- Los organismos públicos y las fechas de normas son opcionales.

En las trampas, `ocultos` contiene los valores que no pueden quedar en ningún elemento del resultado.

## Datos ficticios

Los identificadores tienen dígitos de control correctos, pero usan rangos improbables o inexistentes: DNI desde 99000000, entidad bancaria 9999, matrículas de la serie Z y dominios `example`. España no reserva teléfonos para ficción; se usan los bloques 600 000 y 910 000, así que **no se debe llamar ni enviar mensajes a estos números**. Los nombres se combinan al azar y cualquier coincidencia es casual.

## Limitaciones

Los textos salen de cinco plantillas. Los resultados sirven para comparar modelos y detectar regresiones, pero no predicen por sí solos la tasa de detección en documentos reales. No hay escritura manuscrita ni textos en lenguas cooficiales.
