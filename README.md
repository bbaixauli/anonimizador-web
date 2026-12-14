# anonimizador-web

Aplicación web de anonimización y pseudonimización de texto y documentos. En desarrollo: consulta el [plan general](https://github.com/bbaixauli/anonimizador-web/issues/45).

## Arranque

Requiere Docker con Compose 2.24 o posterior.

```sh
docker compose up --build
```

La aplicación queda en <http://localhost:8000>, y <http://localhost:8000/salud/> indica si tiene acceso a PostgreSQL y Redis. Si algún puerto está ocupado, copia `.env.example` como `.env` y cámbialo.

Los cambios en el código se aplican al guardar, salvo en las tareas: `docker compose restart worker`.

### LDAP de prueba

Escucha en `ldap://localhost:1389` (`ldap://ldap` desde los contenedores), con la base `dc=ejemplo,dc=test`. Todas las contraseñas son `desarrollo`.

| Usuario | Grupo |
| --- | --- |
| `usuario` | `anonimizador-usuarios` |
| `admin` | `anonimizador-administradores` |
| `auditor` | `anonimizador-auditores` |
| `ajeno` | Ninguno: no debe poder entrar |

La cuenta para buscar usuarios es `cn=consulta,dc=ejemplo,dc=test`.

## Desarrollo

Requiere [uv](https://docs.astral.sh/uv/) y Tesseract con los datos de español.

```sh
uv sync
docker compose up --detach --wait postgres
uv run pytest
uv run ruff check . && uv run ruff format .
```

Para crear migraciones:

```sh
DEPURACION=1 CLAVE_SECRETA=desarrollo POSTGRES_PASSWORD=desarrollo uv run python manage.py makemigrations
```

| Directorio | Contenido |
| --- | --- |
| `configuracion/` | Ajustes de Django y Celery |
| `nucleo/` | Página de inicio y estado del servicio |
| `usuarios/` | Modelo de usuario |
| `evaluacion/` | Pruebas técnicas: [corpus](evaluacion/corpus/README.md), [detección](evaluacion/deteccion/README.md), [limpieza de PDF](evaluacion/limpieza/README.md) y [OCR](evaluacion/ocr/README.md) |
| `docs/` | Resultados de las pruebas técnicas |

## Servidor

La guía de despliegue está pendiente ([#37](https://github.com/bbaixauli/anonimizador-web/issues/37)). Para probarlo sin los valores de desarrollo, rellena `.env` a partir de `.env.example` y ejecuta:

```sh
docker compose -f compose.yaml up --build --detach --wait
```

Sin `-f compose.yaml` se aplicaría la configuración de desarrollo, que no es segura. La aplicación solo escucha en `127.0.0.1` y exige HTTPS: necesita delante un proxy que termine TLS y que **siempre sobrescriba** la cabecera `X-Forwarded-Proto`.

## Licencia

[AGPL-3.0](LICENSE)
