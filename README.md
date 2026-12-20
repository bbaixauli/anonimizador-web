# anonimizador-web

Aplicación web de anonimización y pseudonimización de texto y documentos. En desarrollo: consulta el [plan general](https://github.com/bbaixauli/anonimizador-web/issues/45).

## Arranque

Requiere Docker con Compose 2.24 o posterior.

```sh
docker compose up --build
```

La aplicación queda en <http://localhost:8000>; puedes entrar con `usuario` y `desarrollo`. La página <http://localhost:8000/salud/> indica si tiene acceso a PostgreSQL y Redis. Si algún puerto está ocupado, copia `.env.example` como `.env` y cámbialo.

Los cambios en el código se aplican al guardar, salvo en las tareas: `docker compose restart worker validador planificador`.

### LDAP de prueba

Escucha en `ldaps://127.0.0.1:1636` y en `ldap://127.0.0.1:1389`, con o sin StartTLS, con la base `dc=ejemplo,dc=test`. Todas las contraseñas son `desarrollo`.

| Usuario | Grupo |
| --- | --- |
| `usuario` | `anonimizador-usuarios` |
| `gestor` | `anonimizador-usuarios` y `anonimizador-correspondencias` |
| `admin` | `anonimizador-administradores` |
| `auditor` | `anonimizador-auditores` |
| `ajeno` | Ninguno: no debe poder entrar |

La cuenta para buscar usuarios es `cn=consulta,dc=ejemplo,dc=test`, y la de administración, `cn=admin,dc=ejemplo,dc=test`. Al recrear el contenedor se pierden los cambios.

## Desarrollo

Requiere [uv](https://docs.astral.sh/uv/), Tesseract con los datos de español y, para compilar `python-ldap`, un compilador de C y las cabeceras de OpenLDAP y SASL (en Debian, `gcc libldap-dev libsasl2-dev`).

Opcionalmente, LibreOffice: las pruebas de `tests/test_libreoffice.py` abren con él los resultados de Word, PowerPoint y Excel, y se omiten si no está instalado (en la integración continua, no).

```sh
uv sync
uv run playwright install chromium  # para los tests de la interfaz
docker compose up --detach --wait postgres redis ldap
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
| `nucleo/` | Interfaz común, componente de asistente por pasos, logs y estado del servicio |
| `usuarios/` | Acceso con LDAP, roles, límite de intentos y duración de la sesión |
| `motor/` | Detección y sustitución de datos. No depende de Django |
| `evaluacion/` | Pruebas técnicas: [corpus](evaluacion/corpus/README.md), [detección](evaluacion/deteccion/README.md), [limpieza de PDF](evaluacion/limpieza/README.md) y [OCR](evaluacion/ocr/README.md) |
| `auditoria/` | Registro de auditoría |
| `parametros/` | Configuración general y comprobación de conexiones |
| `trabajos/` | Trabajos, contenido cifrado y ejecución en segundo plano |
| `docs/` | Resultados de las pruebas técnicas y [ENS y protección de datos](docs/ens-proteccion-datos.md) |

## Servidor

La instalación, la actualización, el proxy TLS, la supervisión, las copias de seguridad y la capacidad se explican en [docs/despliegue.md](docs/despliegue.md). En resumen: rellena `.env` a partir de `.env.example`, coloca el certificado en `certificados/` y ejecuta:

```sh
docker compose -f compose.yaml --profile proxy up --build --detach --wait
```

Sin `-f compose.yaml` se aplicaría la configuración de desarrollo, que no es segura. La aplicación solo escucha en `127.0.0.1` y exige HTTPS. Con `--profile proxy` se arranca un nginx que termina TLS. Sin ese perfil, hace falta un proxy propio que **siempre sobrescriba** la cabecera `X-Forwarded-Proto` y añada `X-Forwarded-For`.

Manuales: [uso](docs/manual-usuario.md) y [administración](docs/manual-administracion.md). Evaluación con los modelos reales: [docs/guia-evaluacion.md](docs/guia-evaluacion.md). Revisión previa a la puesta en servicio: [docs/revision-seguridad.md](docs/revision-seguridad.md).

### Acceso

- **Directorio:** se configura con las variables `LDAP_*`. Usa `ldaps://`, o `ldap://` con `LDAP_STARTTLS=1`; el certificado se comprueba siempre.
- **LDAP sin cifrar:** `ldap://` sin StartTLS funciona, pero **las contraseñas corporativas viajan en claro por la red**. La aplicación lo avisa en el log cada vez que arranca.
- **Active Directory:** usa `LDAP_ATRIBUTO_USUARIO=sAMAccountName`. Para excluir las cuentas que no son de personas, ajusta `LDAP_FILTRO_USUARIOS`.
- **Diagnóstico:** `python manage.py comprobar_ldap <usuario>` explica por qué una persona no puede entrar. El proxy de salida, la autoridad de certificación propia y `NIVEL_LOGS` se explican en «Red corporativa» y «Diagnóstico» de [docs/despliegue.md](docs/despliegue.md).
- **Límites:** los intentos fallidos y la duración de la sesión se cambian en la configuración de la aplicación. Una baja en el directorio impide entrar de nuevo, pero no cierra la sesión abierta.

#### Roles

Cada rol se asigna a los miembros de uno o varios grupos del directorio. Quien no tenga ninguno de los tres primeros no puede entrar.

| Variable | Permite |
| --- | --- |
| `LDAP_GRUPOS_USUARIO` | Crear trabajos y ver los propios |
| `LDAP_GRUPOS_ADMINISTRADOR` | Configurar la aplicación |
| `LDAP_GRUPOS_AUDITOR` | Consultar la auditoría |
| `LDAP_GRUPOS_CORRESPONDENCIAS` | Además, descargar la tabla de correspondencias de los trabajos propios |

Los roles no se incluyen unos a otros: un administrador que también anonimice documentos debe estar en los dos grupos. Los cambios de grupo se aplican la próxima vez que la persona entre.

#### Cuenta de emergencia

Permite entrar si falla el directorio. Está desactivada por defecto y tiene todos los permisos.

1. Pon `ACCESO_LOCAL=1` en `.env` y aplica el cambio con `docker compose -f compose.yaml up --detach`.
2. La primera vez, crea la cuenta con un nombre que no exista en el directorio: `docker compose -f compose.yaml exec web python manage.py createsuperuser`.
3. Al terminar, vacía `ACCESO_LOCAL` y vuelve a aplicar el cambio. Las sesiones de esa cuenta dejan de valer.

### Antivirus

Los documentos se aceptan solo en los formatos admitidos, reconocidos por su contenido y no por la extensión. Al subirlos solo se comprueban el tamaño y el formato, y se guardan cifrados: así un lote se acepta al momento. Después, el servicio `validador` lee cada uno en un proceso aparte con límites de memoria y tiempo, que se cambian en la configuración. Ningún documento se procesa sin haber superado esta comprobación. Si alguno de un trabajo no se admite, no se procesa ninguno del trabajo y su propietario ve el motivo de cada fichero. Para analizarlos además con ClamAV:

1. Pon `CLAMAV=clamav:3310` en `.env`.
2. Arranca con el perfil del antivirus: `docker compose -f compose.yaml --profile antivirus up --detach --wait`. La primera vez tarda unos minutos en descargar las firmas, y necesita unos 3 GB de memoria.

Con `CLAMAV` configurado, si el antivirus no responde no se acepta ningún fichero. Admite ficheros de hasta 500 MB (`docker/clamav/clamd.conf`). Los rechazos quedan en la auditoría con el motivo y, si es un virus, el nombre de la firma.

### Auditoría

Se registran los accesos, las salidas, los accesos denegados y las operaciones de la aplicación. Nunca se guardan textos, valores detectados ni nombres de fichero.

La aplicación usa una cuenta de base de datos que **no puede modificar ni borrar registros**. Se crea al migrar, con la clave `POSTGRES_CLAVE_APP`. Para eliminar los registros antiguos hace falta la cuenta propietaria:

```sh
docker compose -f compose.yaml run --rm migrar python manage.py caducar_auditoria
```

### Retención y copias de seguridad

Los plazos se cambian en «Configuración → Retención»:

| Qué | Cuándo se borra |
| --- | --- |
| Documento o texto original y detecciones | Al terminar cada documento, también si falla o se cancela |
| Resultados | 24 horas después de terminar el trabajo (por defecto) |
| Trabajos sin enviar | 24 horas después de crearlos (por defecto) |
| Tablas de correspondencias | 30 días después de terminar (por defecto); antes, si la persona la borra |
| Auditoría | 730 días (por defecto), con `caducar_auditoria` |
| Consumo | Se conserva: solo contiene cifras |

Cada persona puede borrar sus trabajos antes de que caduquen. Las tareas periódicas `caducar_trabajos` (cada 10 minutos), `caducar_correspondencias` y `limpiar_temporales` (cada hora) hacen el resto. La última borra los contenidos temporales que hayan quedado tras un corte, las reservas de consumo huérfanas, los ficheros de subida abandonados en `CARPETA_TEMPORAL` y los objetos sin uso del almacenamiento de objetos, si se usa. Con almacenamiento de objetos, `vaciar_papelera` borra cada minuto los objetos del contenido borrado. Todo borrado queda en la auditoría. Si alguno falla, se registra un error en la auditoría y una línea `ALERTA` en el log, que conviene vigilar.

**Copias de seguridad.** Los contenidos se guardan cifrados con `CLAVES_CIFRADO`, pero una copia de la base de datos conserva los resultados y las tablas de correspondencias que había al hacerla. Por eso:

- Guarda las claves de cifrado aparte de las copias. Sin ellas, la copia no permite leer ningún contenido.
- Conserva las copias el menor tiempo posible. Si se puede, no más que las tablas de correspondencias (30 días).
- Si las copias solo deben servir para recuperar la configuración, la auditoría y los catálogos, excluye las tablas `trabajos_contenido` y `trabajos_correspondencias`.
- Con almacenamiento de objetos (`ALMACEN_S3_URL`, ver [docs/despliegue.md](docs/despliegue.md#almacenamiento-de-objetos)), el contenido de los documentos no está en la base de datos ni en sus copias. No copies el bucket.
- Tras restaurar una copia, ejecuta `python manage.py shell -c "from trabajos.tareas import caducar_trabajos, caducar_correspondencias; caducar_trabajos(); caducar_correspondencias()"` para borrar lo que ya había caducado.

### API

La API de lotes está desactivada por defecto. Se activa en «Configuración → API», donde también se fija la vigencia máxima de los tokens (365 días por defecto). Cada persona con permiso para crear trabajos crea sus tokens en «Mis trabajos → Tokens de la API». La configuración del procesamiento se elige al crear el token y no se puede cambiar. Cada token puede limitarse a unas direcciones IP y tener sus propios límites de documentos. La documentación está en `/api/` y la especificación OpenAPI en `/api/v1/openapi.json`.

Solo se guarda el hash del token, que se muestra una vez. Deja de funcionar si caduca, si se revoca o si su propietario deja de tener acceso en el directorio (se comprueba cada 5 minutos como mucho). Los lotes se procesan igual que los de la web y quedan en la auditoría con `canal: api` y el identificador del token.

## Licencia

[AGPL-3.0](LICENSE)
