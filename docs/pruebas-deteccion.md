# Pruebas de la detección con los modelos reales (#2)

Qué hay que ejecutar, en qué orden, qué anotar y cómo decidir para cerrar #2. La preparación del equipo y de la conexión con LiteLLM está en la [guía de evaluación](guia-evaluacion.md#0-preparar). Esta guía la detalla para la detección.

Todo se hace con el **corpus sintético**. No uses documentos reales: los informes muestran los valores que no se han detectado.

## Lo que ya se sabe sin el modelo

Con el corpus por defecto y solo reglas (`uv run python -m evaluacion.deteccion`, sin conexión):

| | Umbral 0,5 | Umbral 0,7 | Umbral 0,9 |
|---|---|---|---|
| Exhaustividad | 67,5 % | 67,5 % | 43,5 % |
| Negativos marcados | 4 de 104 | 0 de 104 | 0 de 104 |

- Las reglas cubren todos los identificadores, fechas, domicilios y organizaciones del corpus.
- **PERSONA (16,8 %) y LUGAR (0 %) dependen del modelo.** Son los que deciden la elección.
- Con umbral 0,7 se pierde lo mismo que con 0,5, pero no se marca ningún negativo. Hay que confirmarlo combinando con el modelo (prueba 5).

## Antes de empezar

1. Prepara el equipo y comprueba la conexión, como en la [guía de evaluación](guia-evaluacion.md#0-preparar). Al final, `--listar-modelos` debe mostrar los modelos.
2. Anota los **modelos candidatos**, que son los que se podrían usar en producción: los de la lista que admiten salida estructurada y cuyo coste y latencia sean asumibles. Con dos o tres basta.
3. Genera un corpus algo mayor que el de por defecto, para que un fallo suelto no mueva tanto los porcentajes:

   ```sh
   uv run python -m evaluacion.corpus --variantes 10   # unos 10 casos y 25 páginas equivalentes
   ```

4. Guarda cada informe con su propio nombre (`--informe`): si no, cada ejecución sobrescribe `docs/evaluacion-deteccion.md`.

Calcula el tiempo con la prueba 1: cada combinación de modelo, fragmento y solape recorre el corpus entero.

## Pruebas

### 1. Prueba de humo, por modelo

```sh
uv run python -m evaluacion.deteccion --modelos MODELO --limite 1 --informe /tmp/humo-MODELO.md
```

- **Debe salir:** 0 casos fallidos y un formato de salida aceptado (el informe dice cuál).
- **Si falla:** busca el error en la tabla de opciones de [evaluacion/deteccion/README.md](../evaluacion/deteccion/README.md#opciones-útiles). Las causas habituales son un modelo que no admite `temperature`, una respuesta cortada, un esquema JSON que no se respeta o errores 429. Anota la opción que lo resuelve: habrá que trasladarla a la aplicación.
- **Anota:** segundos por página, para calcular cuánto tardarán las demás pruebas.

Descarta el modelo si no se consigue 0 casos fallidos con ninguna opción.

### 2. Comparar los modelos

Con el fragmento por defecto (3.000 caracteres, solape de 200):

```sh
uv run python -m evaluacion.deteccion --modelos MODELO_A,MODELO_B,MODELO_C --informe docs/evaluacion-deteccion-modelos.md
```

Para cada modelo, en la fila «Reglas + LLM»:

| Anota | Criterio |
|---|---|
| Exhaustividad de PERSONA, LUGAR, ORGANIZACION, DOMICILIO, FECHA_NACIMIENTO y FECHA | Que llegue al objetivo de cada infotipo: 95 % en PERSONA, DOMICILIO y FECHA_NACIMIENTO, y 90 % en LUGAR, ORGANIZACION y FECHA |
| Exhaustividad total | La más alta. Un dato no cubierto es una fuga |
| Casos fallidos | 0. En la aplicación, un fallo del modelo hace fallar el documento |
| Precisión y negativos marcados | Que no oculte tanto de más que el resultado sea ilegible |
| Segundos y tokens por página | Para el coste y para la capacidad (prueba 7) |

**Cómo elegir:** el primer modelo que cumpla los objetivos de todos los infotipos con 0 fallos. Si cumplen varios, el más rápido o barato. Si no cumple ninguno, el de mayor exhaustividad en PERSONA y LUGAR, y en la prueba 8 se decide qué hacer.

### 3. Solo lo que depende del contexto

Con el modelo elegido, pidiéndole solo PERSONA, LUGAR, ORGANIZACION, DOMICILIO, FECHA_NACIMIENTO y FECHA, y dejando lo demás a las reglas:

```sh
uv run python -m evaluacion.deteccion --modelos MODELO --infotipos-llm contexto --informe docs/evaluacion-deteccion-contexto.md
```

Compara con la prueba 2. Si la exhaustividad es la misma y bajan los tokens y el tiempo por página, anótalo. **La aplicación no tiene todavía esta opción**: si compensa, se añade.

### 4. Tamaño de fragmento

```sh
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos 1500,3000,6000 --solapes 200 --informe docs/evaluacion-deteccion-fragmentos.md
```

- Con fragmentos mayores hay menos peticiones y más contexto, pero el modelo puede saltarse datos o cortar la respuesta.
- **Elige** el mayor tamaño que no pierda exhaustividad respecto al mejor y no tenga casos fallidos.
- El solape no hace falta probarlo: la aplicación usa 200 caracteres, o la cuarta parte del fragmento si es menor. Si hay datos partidos entre fragmentos, en la sección «Errores» del informe, prueba también `--solapes 0,200,400`.

### 5. Umbral de las reglas

Con el modelo y el fragmento elegidos:

```sh
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --umbral 0.5 --informe docs/evaluacion-deteccion-umbral-05.md
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --umbral 0.7 --informe docs/evaluacion-deteccion-umbral-07.md
```

**Elige** el umbral más alto que no baje la exhaustividad de «Reglas + LLM». Sin el modelo, 0,7 quita los negativos marcados sin perder nada.

### 6. Estabilidad

El modelo no responde siempre igual, ni siquiera con `temperature` 0. Repite la configuración elegida dos veces y una tercera con otro corpus:

```sh
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --umbral U --informe docs/evaluacion-deteccion-repeticion.md
uv run python -m evaluacion.corpus --variantes 10 --semilla 2
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --umbral U --informe docs/evaluacion-deteccion-semilla-2.md
```

**Debe salir:** los mismos infotipos cumplen el objetivo en las tres ejecuciones y la exhaustividad total varía poco (menos de 1 o 2 puntos). Si un infotipo cumple unas veces y otras no, cuenta como que no cumple.

Vuelve a generar el corpus con la semilla 1 (`--semilla 1`) antes de seguir, para comparar con lo anterior.

### 7. Peticiones simultáneas y tiempo máximo

```sh
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --concurrencia 1 --informe /tmp/c1.md
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --concurrencia 4 --informe /tmp/c4.md
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos N --concurrencia 8 --informe /tmp/c8.md
```

- **Elige** la concurrencia más alta que baje el tiempo por página sin errores 429 ni tiempos de espera. Es «Peticiones simultáneas por documento»; la de toda la instalación debe ser la que admita el servidor del modelo.
- El «Tiempo máximo de cada petición» debe ser holgado respecto a la latencia más alta medida: al menos el doble.
- Para saber cuántos documentos por hora admite la instalación, con varias personas a la vez, está la prueba de carga ([evaluacion/carga/README.md](../evaluacion/carga/README.md)).

### 8. Revisar los errores

En la sección «Errores» del mejor informe, agrupa los datos no detectados:

| Si los fallos son… | Qué hacer |
|---|---|
| Siempre del mismo tipo, por ejemplo nombres con partícula («de la») o lugares que también son nombres | Mejorar la descripción del infotipo en `motor/infotipos.py` y repetir la prueba 2 con ese modelo |
| Datos partidos entre fragmentos | Más solape (prueba 4) |
| PERSONA o LUGAR siguen por debajo del objetivo con el mejor modelo | Valorar un modelo de NER local como apoyo: es la decisión abierta de #2 |
| Sueltos y variados | Normal en un modelo. Valorar si el objetivo propuesto es realista |

Revisa también los **negativos marcados**: si el modelo oculta siempre lo mismo (cargos, nombres de organismos), también se corrige en la descripción.

## Qué devolver

Sube en una rama, o pásame, los informes de `docs/evaluacion-deteccion-*.md` y esta tabla rellena. Los informes solo tienen datos del corpus sintético, así que se pueden compartir. Los datos en bruto de `evaluacion/deteccion/resultados/` quedan fuera de Git.

| Decisión | Valor | Prueba | Dónde se aplica |
|---|---|---|---|
| Modelo de detección | | 2 | Administración → «Modelo de lenguaje» → «Modelo de detección» |
| Opciones del modelo (`--parametros`, `--formato`) | | 1 | Administración → «Modelo de lenguaje» |
| ¿Pedir al modelo solo lo que depende del contexto? | sí / no | 3 | Opción nueva, si compensa |
| Caracteres por fragmento | | 4 | Administración → «Modelo de lenguaje» → «Caracteres por fragmento» |
| Confianza mínima de las reglas | | 5 | Administración → «Proceso» → «Confianza mínima de las reglas» |
| ¿Resultados estables? | sí / no | 6 | — |
| Peticiones simultáneas por documento y en toda la instalación, y tiempo máximo de cada petición | | 7 | Administración → «Modelo de lenguaje» |
| Objetivos por infotipo que cambiar | | 2, 6 y 8 | `objetivo` en `motor/infotipos.py` |
| Descripciones de infotipos que mejorar | | 8 | `motor/infotipos.py` |
| ¿Hace falta un NER local? | sí / no | 8 | Issue nueva, si hace falta |

Con eso actualizo los objetivos, las descripciones y la documentación, y se cierra #2.
