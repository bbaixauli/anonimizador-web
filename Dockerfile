FROM python:3.15-slim AS dependencias
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups

FROM python:3.15-slim
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DIRECTORIO_ESTATICOS=/opt/estaticos
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=dependencias /opt/venv /opt/venv
WORKDIR /app
COPY manage.py LICENSE ./
COPY configuracion configuracion
COPY nucleo nucleo
COPY usuarios usuarios
# La clave solo permite cargar los ajustes: no queda en la imagen.
RUN CLAVE_SECRETA=construccion python manage.py collectstatic --noinput
USER app
EXPOSE 8000
CMD ["gunicorn", "configuracion.wsgi", "--bind=0.0.0.0:8000", "--workers=3", "--worker-tmp-dir=/dev/shm", "--access-logfile=-"]
