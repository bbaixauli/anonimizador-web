FROM python:3.13-slim AS dependencias
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
# python-ldap no se distribuye compilado
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libldap-dev libsasl2-dev
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Detrás de un proxy que inspecciona el tráfico cifrado, su autoridad (CERTIFICADO_CA, un secreto de la
# construcción en compose.yaml) se añade a las del sistema para descargar los paquetes. Sin ella, quedan las
# públicas. Solo está en esta etapa: la imagen final no la incluye y la aplicación la lee al arrancar.
RUN --mount=type=secret,id=ca_organizacion \
    if grep -q "BEGIN CERTIFICATE" /run/secrets/ca_organizacion 2>/dev/null; then \
        cp /run/secrets/ca_organizacion /usr/local/share/ca-certificates/organizacion.crt \
        && update-ca-certificates; \
    fi \
    && SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt uv sync --frozen --no-default-groups \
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
# Procesos, hilos y plazos en gunicorn.conf.py; se cambian con GUNICORN_CMD_ARGS.
CMD ["gunicorn", "configuracion.wsgi"]
