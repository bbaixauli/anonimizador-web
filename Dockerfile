FROM python:3.13-slim AS dependencias
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
# python-ldap no se distribuye compilado
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libldap-dev libsasl2-dev
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups \
    # Certificados y claves de prueba de python-ldap: no se usan y los analizadores los marcan como secretos.
    && rm -rf /opt/venv/lib/python3.13/site-packages/slapdtest

FROM python:3.13-slim
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DIRECTORIO_ESTATICOS=/opt/estaticos
# Tesseract con castellano, catalán y valenciano, gallego, euskera e inglés, y la detección de orientación
# Se aplican las actualizaciones de seguridad publicadas después de la imagen base. pip no hace falta en
# ejecución, y sus bibliotecas internas suelen tener vulnerabilidades conocidas.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends libldap2 \
    tesseract-ocr tesseract-ocr-spa tesseract-ocr-cat tesseract-ocr-glg tesseract-ocr-eus tesseract-ocr-osd \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes --quiet pip
RUN useradd --system --uid 10001 --no-create-home app \
    # Carpeta de los ficheros subidos: el volumen que se monte en ella hereda el propietario.
    && mkdir /subidas && chown app /subidas
COPY --from=dependencias /opt/venv /opt/venv
WORKDIR /app
COPY . .
# La clave solo permite cargar los ajustes: no queda en la imagen.
RUN CLAVE_SECRETA=construccion python manage.py collectstatic --noinput
USER app
EXPOSE 8000
# Con hilos, las subidas grandes no dejan esperando a las demás peticiones, como la consulta del progreso.
# El plazo cubre la recepción de un lote grande por una red lenta. Se puede cambiar con GUNICORN_CMD_ARGS en el
# entorno, por ejemplo "--workers=5 --threads=16".
CMD ["gunicorn", "configuracion.wsgi", "--bind=0.0.0.0:8000", "--workers=3", "--worker-class=gthread", "--threads=8", "--timeout=300", "--worker-tmp-dir=/dev/shm", "--access-logfile=-"]
