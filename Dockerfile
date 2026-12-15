FROM python:3.13-slim AS dependencias
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
# python-ldap no se distribuye compilado
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev libldap-dev libsasl2-dev
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups

FROM python:3.13-slim
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DIRECTORIO_ESTATICOS=/opt/estaticos
# Tesseract con castellano, catalán y valenciano, gallego, euskera e inglés, y la detección de orientación
RUN apt-get update && apt-get install -y --no-install-recommends libldap2 \
    tesseract-ocr tesseract-ocr-spa tesseract-ocr-cat tesseract-ocr-glg tesseract-ocr-eus tesseract-ocr-osd \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=dependencias /opt/venv /opt/venv
WORKDIR /app
COPY . .
# La clave solo permite cargar los ajustes: no queda en la imagen.
RUN CLAVE_SECRETA=construccion python manage.py collectstatic --noinput
USER app
EXPOSE 8000
CMD ["gunicorn", "configuracion.wsgi", "--bind=0.0.0.0:8000", "--workers=3", "--worker-tmp-dir=/dev/shm", "--access-logfile=-"]
