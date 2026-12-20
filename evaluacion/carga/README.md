# Prueba de carga

Envía a la vez, por la API, lotes de documentos generados. Espera a que terminen, descarga el ZIP y lo comprueba. Al final resume:

- el tiempo que se tarda en aceptar un lote;
- el ritmo de proceso, en documentos y páginas por minuto;
- la duración de cada lote;
- los errores.

El modelo de lenguaje está simulado (`modelo_falso.py`): responde con una latencia fija (`LATENCIA`, 1,5 s por defecto) y detecta los nombres que usa el generador. Así se mide la capacidad de la aplicación sin depender del modelo. Con un modelo real, súmale su tiempo de respuesta.

**Solo en una instalación de prueba:** crea cuentas y cambia la configuración.

```sh
# 1. Instalación de servidor con el modelo simulado (y, si se quiere, el proxy)
C="docker compose -f compose.yaml -f evaluacion/carga/compose.yaml --profile proxy"
$C up --build --detach --wait

# 2. Activa la API, configura el modelo simulado y crea 5 cuentas con un token cada una
$C run --rm -T -e CARGA_PERSONAS=5 migrar python manage.py shell < evaluacion/carga/preparar.py | grep ^anon_ > tokens.txt

# 3. Cinco personas envían a la vez un lote de 100 documentos de 2 páginas
uv run python -m evaluacion.carga --url https://anonimizador.ejemplo/api/v1/ --tokens tokens.txt \
    --documentos 100 --paginas 2 --json resultados.json
```

Opciones:

- `--ca`: certificado de la autoridad, si el servidor usa uno propio.
- `--lotes`: lotes seguidos de cada persona.
- `--personas`: cuántos tokens se usan.
- `--tipo`: `texto` (por defecto), `escaneado` (cada página es una imagen, que se lee con OCR) o `mixto` (la mitad de cada).
- `--tamano`: MB mínimos de cada documento, para probar ficheros grandes. Se añade una imagen de ruido diminuta, que no se comprime ni se lee.
- `--metricas` y `--supervision`: dirección de `/metricas/` y `TOKEN_SUPERVISION`. El resumen añade la media de cada fase, la espera en la cola y la comprobación de los ficheros, y las peticiones al modelo, durante la prueba.
- `--contenedores`: mide la memoria máxima de cada contenedor con `docker stats` (o Podman). Por defecto, los que contienen `anonimizador` en el nombre.

Para variar el número de tareas en paralelo, cambia `TAREAS_SIMULTANEAS` y vuelve a arrancar el worker. La orden termina con error si algún lote no se completa entero.
