# Guía de evaluación con los modelos reales

Lo que falta para cerrar las issues de evaluación. Hay que hacerlo dentro de la red de la organización, con el servidor LiteLLM y sus modelos:

| Issue | Qué falta | Sección |
| --- | --- | --- |
| #2 y #14 | Medir la detección con los modelos reales y elegir modelo, fragmento y umbral | [1](#1-detección-2-y-14) |
| #4 | Medir el OCR con el modelo con visión y decidir cuándo usarlo | [2](#2-ocr-con-visión-4) |
| #11 | Confirmar que LiteLLM no guarda los textos | [3](#3-litellm-no-guarda-los-textos-11) |

Todo se hace con el **corpus sintético**, que tiene datos inventados. No uses documentos reales: los informes muestran los valores que no se han detectado.

## 0. Preparar

Hace falta un equipo con acceso a LiteLLM, el propio servidor u otro, con:

- una copia del repositorio;
- [uv](https://docs.astral.sh/uv/);
- Tesseract con los datos de español y de orientación. En Debian o Ubuntu: `sudo apt install tesseract-ocr tesseract-ocr-spa tesseract-ocr-osd`.

No se puede ejecutar dentro de los contenedores: la imagen no incluye la evaluación y su sistema de ficheros es de solo lectura.

```sh
cd anonimizador-web
uv sync
uv run python -m evaluacion.corpus                # genera el corpus sintético

export LITELLM_BASE_URL=https://litellm.ejemplo.es/v1
read -rs LITELLM_API_KEY && export LITELLM_API_KEY   # la clave no queda en el historial
# Solo si hacen falta, como en la aplicación (ver «Red corporativa» en despliegue.md):
export HTTPS_PROXY=http://proxy.ejemplo.es:3128 NO_PROXY=.ejemplo.es
export CERTIFICADO_CA=/ruta/ca-organizacion.crt

uv run python -m evaluacion.deteccion --listar-modelos
```

Si no lista los modelos, el mensaje indica la causa (DNS, conexión, certificado, proxy), como el botón «Comprobar la conexión» de la aplicación.

## 1. Detección (#2 y #14)

Las pruebas paso a paso, con qué anotar y cómo decidir en cada una, están en [pruebas-deteccion.md](pruebas-deteccion.md). Aquí, el resumen:

```sh
# Prueba rápida, un caso, para ver que el modelo responde bien
uv run python -m evaluacion.deteccion --modelos MODELO --limite 1 --informe /tmp/prueba.md

# a) Comparar los modelos candidatos (de dos en dos o todos a la vez)
uv run python -m evaluacion.deteccion --modelos MODELO_A,MODELO_B,MODELO_C

# b) Con el mejor, comparar tamaños de fragmento y el umbral de las reglas
uv run python -m evaluacion.deteccion --modelos MODELO --fragmentos 1500,3000,6000 --solapes 200
uv run python -m evaluacion.deteccion --modelos MODELO --umbral 0.7
```

Cada ejecución sobrescribe `docs/evaluacion-deteccion.md`. Guarda una copia entre ejecuciones (por ejemplo, con `--informe docs/evaluacion-deteccion-modelos.md`). Si algo falla, la tabla de opciones de `evaluacion/deteccion/README.md` indica qué probar: modelos que no admiten `temperature`, respuestas cortadas, errores 429…

### Qué mirar

| En el informe | Qué buscar |
| --- | --- |
| **Exhaustividad por infotipo** | Que «Reglas + LLM» cumpla el objetivo en todos. Lo más difícil son los que dependen del contexto: PERSONA, LUGAR, ORGANIZACION, DOMICILIO y FECHA_NACIMIENTO. Un dato no cubierto es una fuga |
| **Casos fallidos** | Deben ser 0. En la aplicación, un fallo del modelo hace fallar el documento |
| **Precisión y negativos marcados** | Cuánto se oculta de más. Importa menos que la exhaustividad, pero mucho ruido hace ilegible el resultado |
| **s/página, latencia y tokens por página** | El tiempo y el coste de cada página. Con la prueba de carga (`evaluacion/carga`), dicen cuántos documentos por hora se pueden procesar |
| **Errores** | Los datos no detectados: si son siempre del mismo tipo, quizá baste con mejorar la descripción del infotipo en `motor/infotipos.py` |

### Qué decidir y dónde se aplica

| Decisión | Dónde |
| --- | --- |
| Modelo de detección | Administración → «Modelo de lenguaje» → «Modelo de detección» |
| Tamaño de fragmento | Administración → «Modelo de lenguaje» → «Caracteres por fragmento». El solape lo calcula la aplicación: 200 caracteres o la cuarta parte del fragmento, lo que sea menor |
| Peticiones simultáneas y tiempo máximo | Administración → «Modelo de lenguaje», según la latencia medida y lo que admita el servidor del modelo |
| Umbral de las reglas | Administración → «Proceso» → «Confianza mínima de las reglas» (0,5 en la evaluación es 50 %) |
| Objetivos mínimos por infotipo | Son una propuesta (`objetivo` en `motor/infotipos.py`): confírmalos o dime cuáles cambiar |
| ¿Hace falta un modelo de NER local? | Solo si, con el mejor modelo, PERSONA o LUGAR siguen por debajo de su objetivo |

## 2. OCR con visión (#4)

Solo si hay un modelo con visión en LiteLLM.

```sh
uv run python -m evaluacion.ocr --listar-modelos
uv run python -m evaluacion.ocr --modelos MODELO_VISION --limite 2 --informe /tmp/ocr.md   # prueba rápida
uv run python -m evaluacion.ocr --modelos MODELO_VISION                                  # completa
```

El informe queda en `docs/evaluacion-ocr.md`. Las opciones para los errores habituales están en `evaluacion/ocr/README.md`.

### Qué mirar

- **«Tesseract + modelo» frente a «Tesseract, página corregida»:** es la mejora real.
- **Palabras de más:** si son muchas, el modelo inventa o corrige texto.
- **Datos dentro de su caja:** si el porcentaje es bajo, confirma que las coordenadas del modelo no sirven para borrar. La aplicación no las usa: sitúa el texto del modelo con las posiciones de Tesseract.
- **Líneas sin situar:** texto del modelo que no se encuentra en lo que leyó Tesseract. Si contiene un dato, la aplicación tacha la zona entera, así que muchas líneas sin situar significan tachaduras grandes.
- **Segundos por página:** sobre todo si se piensa usar «siempre».

### Qué decidir

| Decisión | Dónde |
| --- | --- |
| Modelo con visión | Administración → «Modelo de lenguaje» → «Modelo con visión». Después, «Probar el modelo con visión» |
| Cuándo usarlo | Administración → «Lectura de escaneados» → «Uso del modelo con visión»: desactivado, solo en páginas dudosas o siempre. «Siempre» es lo que menos datos deja sin detectar, pero es lo más lento |
| Resolución y confianza mínima | Administración → «Lectura de escaneados», si los resultados con letra pequeña son malos |

## 3. LiteLLM no guarda los textos (#11)

Lo tiene que confirmar quien administre LiteLLM, con la lista de «LiteLLM» de [ens-proteccion-datos.md](ens-proteccion-datos.md): `store_prompts_in_spend_logs` desactivado, sin envío a herramientas de observación, sin caché, sin registro detallado y sin registro en el servidor del modelo.

Para comprobarlo:

1. Procesa en la aplicación un texto con una palabra inventada, por ejemplo «Zarandajo», marcada como dato (en la revisión o con una lista propia).
2. Búscala en la aplicación. Los dos comandos deben dar 0:

   ```sh
   docker compose -f compose.yaml logs 2>&1 | grep -ci zarandajo
   docker compose -f compose.yaml exec postgres pg_dump -U anonimizador anonimizador | grep -ci zarandajo
   ```

3. Búscala también en la base de datos y los logs de LiteLLM y del servidor del modelo, y en las herramientas conectadas a ellos.

## 4. Al terminar

Pásame, o sube en una rama, los informes `docs/evaluacion-deteccion.md` y `docs/evaluacion-ocr.md` y las decisiones de las tablas anteriores. Los informes solo tienen datos del corpus sintético, así que se pueden compartir; los datos en bruto de `evaluacion/*/resultados/` quedan fuera de Git. Con eso actualizo la documentación, los objetivos y las issues, y se pueden cerrar.
