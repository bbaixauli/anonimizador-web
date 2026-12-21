"""Ajustes de Django. Todo lo que depende del entorno se lee de variables: ver `.env.example`."""

import os
from pathlib import Path

import ldap
from django.core.exceptions import ImproperlyConfigured
from django_auth_ldap.config import LDAPSearch, MemberDNGroupType, NestedMemberDNGroupType

from nucleo import logs
from usuarios.roles import DAN_ACCESO, Rol, normalizar_dn

BASE_DIR = Path(__file__).resolve().parent.parent

# Los secretos se pueden dar también en un fichero, con la variable NOMBRE_FILE (secretos de Docker: ver
# compose.secretos.yaml). Así no quedan en `.env` ni en la configuración de los contenedores. Un fichero vacío
# equivale a no indicarlo; del contenido solo se quita el salto de línea final.
SECRETOS = (
    "CLAVE_SECRETA",
    "CLAVES_CIFRADO",
    "POSTGRES_PASSWORD",
    "POSTGRES_CLAVE_APP",
    "LDAP_CLAVE",
    "OIDC_SECRETO",
    "KEYCLOAK_BD_CLAVE",
    "LITELLM_API_KEY",
    "SMTP_CLAVE",
    "TOKEN_SUPERVISION",
    "ALMACEN_S3_SECRETO",
)


def _leer_secretos() -> None:
    for nombre in SECRETOS:
        ruta = os.environ.get(f"{nombre}_FILE", "").strip()
        if not ruta:
            continue
        if os.environ.get(nombre, "").strip():
            raise ImproperlyConfigured(f"{nombre} y {nombre}_FILE: indica solo uno de los dos")
        try:
            valor = Path(ruta).read_text().rstrip("\r\n")
        except OSError as e:
            raise ImproperlyConfigured(f"no se puede leer {nombre}_FILE: {e.strerror}") from None
        if valor:
            os.environ[nombre] = valor  # el resto de los ajustes y las órdenes de manage.py lo leen de aquí


_leer_secretos()


def lista(variable: str) -> list[str]:
    return [v.strip() for v in os.environ.get(variable, "").split(",") if v.strip()]


DEBUG = os.environ.get("DEPURACION", "") == "1"
SECRET_KEY = os.environ.get("CLAVE_SECRETA", "")
if not SECRET_KEY:
    raise ImproperlyConfigured("falta la variable de entorno CLAVE_SECRETA")

# `localhost` permite comprobar el estado desde dentro del contenedor; `web`, leer las métricas desde otro
# contenedor de la instalación (Prometheus, en el perfil supervision).
ALLOWED_HOSTS = [*lista("HOSTS_PERMITIDOS"), "localhost", "127.0.0.1", "web"]
# Dirección con la que se llega a la aplicación, para los enlaces de los correos: https://anonimizador.ejemplo.es
URL_PUBLICA = os.environ.get("URL_PUBLICA", "").rstrip("/")
if URL_PUBLICA and not URL_PUBLICA.startswith(("https://", "http://")):
    raise ImproperlyConfigured("URL_PUBLICA debe ser una dirección completa: https://…")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "nucleo",
    "usuarios",
    "auditoria",
    "parametros",
    "catalogo",
    "trabajos",
    "api",
    "django.forms",  # detrás de las propias, para poder sustituir sus plantillas
]

# Un texto largo no cabe en el límite por defecto. La longitud exacta la comprueba cada formulario.
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024**2
# Los ficheros subidos de más de 2,5 MB pasan por esta carpeta mientras dura la petición. Lo que quede por un
# corte se borra cada hora (`limpiar_temporales`).
FILE_UPLOAD_TEMP_DIR = os.environ.get("CARPETA_TEMPORAL") or None

MIDDLEWARE = [
    "nucleo.logs.Peticion",  # primero: identifica en los logs todo lo que hace la petición
    "django.middleware.security.SecurityMiddleware",
    "nucleo.seguridad.politica_de_contenido",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "usuarios.sesion.CaducidadSesion",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",  # todo es privado salvo lo que se marque
    "django.contrib.messages.middleware.MessageMiddleware",
    "auditoria.denegados.RegistrarDenegados",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "trabajos.almacen.Fallos",
]

ROOT_URLCONF = "configuracion.urls"
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"  # usa nucleo/templates/django/forms
WSGI_APPLICATION = "configuracion.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "trabajos.avisos.contexto",
                "nucleo.navegacion.navegacion",
                "nucleo.contexto.aplicacion",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "NAME": os.environ.get("POSTGRES_DB", "anonimizador"),
        "USER": os.environ.get("POSTGRES_USER", "anonimizador"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "OPTIONS": {"connect_timeout": 5},
        # Cada proceso (o hilo de gunicorn) reutiliza su conexión entre peticiones, en vez de abrir una cada vez.
        "CONN_MAX_AGE": int(os.environ.get("CONEXION_BD_SEGUNDOS", "") or 60),
        "CONN_HEALTH_CHECKS": True,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Acceso

AUTH_USER_MODEL = "usuarios.Usuario"
LOGIN_URL = "acceso"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "acceso"
AUTHENTICATION_BACKENDS = []

# Antivirus (clamd), opcional: servidor:puerto. Si está, ningún fichero se acepta sin analizarlo.
CLAMAV = os.environ.get("CLAMAV", "").strip()
# Token para /salud/servicios/ y /metricas/. Sin él, no responden.
TOKEN_SUPERVISION = os.environ.get("TOKEN_SUPERVISION", "").strip()

# Lo que admite el proxy en una petición (sintaxis de nginx: 5g, 500m...). Lo aplica el proxy; la aplicación solo
# lo usa para avisar en «Entorno» si los límites de «Configuración → Documentos» lo superan.
PETICION_MAXIMA = (os.environ.get("PETICION_MAXIMA", "") or "5g").strip().lower()

# Cuenta de emergencia, por si falla el directorio. Va primero para no depender de él.
if os.environ.get("ACCESO_LOCAL", "") == "1":
    AUTHENTICATION_BACKENDS.append("django.contrib.auth.backends.ModelBackend")
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 16},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

# Con LDAP_ACCESO=0 el directorio no se usa para entrar en la aplicación: solo lo usan Keycloak (perfil identidad)
# y Grafana.
if (servidor := os.environ.get("LDAP_SERVIDOR", "")) and os.environ.get("LDAP_ACCESO", "") != "0":

    def obligatoria(variable: str) -> str:
        if not (valor := os.environ.get(variable, "").strip()):
            raise ImproperlyConfigured(f"falta la variable de entorno {variable}")
        return valor

    AUTHENTICATION_BACKENDS.append("usuarios.ldap.AccesoLDAP")
    AUTH_LDAP_SERVER_URI = servidor
    AUTH_LDAP_START_TLS = os.environ.get("LDAP_STARTTLS", "") == "1"
    if not all(uri.startswith(("ldap://", "ldaps://")) for uri in servidor.split()):
        raise ImproperlyConfigured("LDAP_SERVIDOR debe empezar por ldaps:// o ldap://")
    if AUTH_LDAP_START_TLS and "ldaps://" in servidor:
        raise ImproperlyConfigured("LDAP_STARTTLS=1 solo se puede usar con ldap://")
    AUTH_LDAP_BIND_DN = obligatoria("LDAP_USUARIO")
    AUTH_LDAP_BIND_PASSWORD = obligatoria("LDAP_CLAVE")
    AUTH_LDAP_CONNECTION_OPTIONS = {
        ldap.OPT_REFERRALS: 0,
        ldap.OPT_NETWORK_TIMEOUT: 5,
        ldap.OPT_TIMEOUT: 10,
        ldap.OPT_X_TLS_REQUIRE_CERT: ldap.OPT_X_TLS_DEMAND,
        ldap.OPT_X_TLS_PROTOCOL_MIN: ldap.OPT_X_TLS_PROTOCOL_TLS1_2,
    }
    if autoridad := os.environ.get("LDAP_CERTIFICADO_CA", ""):
        AUTH_LDAP_CONNECTION_OPTIONS[ldap.OPT_X_TLS_CACERTFILE] = autoridad
    AUTH_LDAP_CONNECTION_OPTIONS[ldap.OPT_X_TLS_NEWCTX] = 0  # aplica las opciones TLS: debe ir al final

    AUTH_LDAP_ATRIBUTO_USUARIO = os.environ.get("LDAP_ATRIBUTO_USUARIO", "") or "uid"
    AUTH_LDAP_USER_SEARCH = LDAPSearch(
        obligatoria("LDAP_BASE_USUARIOS"),
        ldap.SCOPE_SUBTREE,
        os.environ.get("LDAP_FILTRO_USUARIOS", "") or f"({AUTH_LDAP_ATRIBUTO_USUARIO}=%(user)s)",
    )
    AUTH_LDAP_USER_ATTR_MAP = {
        "first_name": os.environ.get("LDAP_ATRIBUTO_NOMBRE", "") or "givenName",
        "last_name": os.environ.get("LDAP_ATRIBUTO_APELLIDOS", "") or "sn",
        "email": os.environ.get("LDAP_ATRIBUTO_CORREO", "") or "mail",
    }
    AUTH_LDAP_GROUP_SEARCH = LDAPSearch(
        obligatoria("LDAP_BASE_GRUPOS"),
        ldap.SCOPE_SUBTREE,
        os.environ.get("LDAP_FILTRO_GRUPOS", "") or "(|(objectClass=groupOfNames)(objectClass=group))",
    )
    anidados = os.environ.get("LDAP_GRUPOS_ANIDADOS", "") == "1"
    AUTH_LDAP_GROUP_TYPE = (NestedMemberDNGroupType if anidados else MemberDNGroupType)("member")
    AUTH_LDAP_GRUPOS_POR_ROL = {}
    for rol in Rol:
        variable = f"LDAP_GRUPOS_{rol.name}"
        try:
            # Los DN contienen comas: se separan con punto y coma.
            AUTH_LDAP_GRUPOS_POR_ROL[rol] = {
                normalizar_dn(dn) for dn in os.environ.get(variable, "").split(";") if dn.strip()
            }
        except ldap.DECODING_ERROR as e:
            raise ImproperlyConfigured(f"{variable} contiene un DN incorrecto") from e
    if not any(AUTH_LDAP_GRUPOS_POR_ROL[rol] for rol in DAN_ACCESO):
        raise ImproperlyConfigured("falta indicar qué grupos pueden entrar: LDAP_GRUPOS_USUARIO")

# Acceso con OpenID Connect (Keycloak, AD FS, Entra ID…), solo o junto al directorio: ver `usuarios.oidc`. Con
# LDAP_SERVIDOR se muestra el formulario; con OIDC_EMISOR, el enlace al proveedor; con los dos, ambos.
OIDC_EMISOR = os.environ.get("OIDC_EMISOR", "").strip().rstrip("/")
OIDC_CLIENTE = OIDC_SECRETO = OIDC_ACR_SEGUNDO_FACTOR = ""
if OIDC_EMISOR:
    if not OIDC_EMISOR.startswith("https://") and not (DEBUG and OIDC_EMISOR.startswith("http://")):
        raise ImproperlyConfigured("OIDC_EMISOR debe empezar por https://")
    OIDC_CLIENTE = os.environ.get("OIDC_CLIENTE", "").strip()
    OIDC_SECRETO = os.environ.get("OIDC_SECRETO", "").strip()
    if not (OIDC_CLIENTE and OIDC_SECRETO):
        raise ImproperlyConfigured("OIDC_EMISOR necesita OIDC_CLIENTE y OIDC_SECRETO")
    OIDC_AMBITOS = ["openid", "profile", "email", *os.environ.get("OIDC_AMBITOS", "").split()]
    OIDC_RECLAMACION_USUARIO = os.environ.get("OIDC_RECLAMACION_USUARIO", "").strip() or "preferred_username"
    OIDC_RECLAMACION_GRUPOS = os.environ.get("OIDC_RECLAMACION_GRUPOS", "").strip() or "groups"
    # Los valores de la reclamación de grupos que dan cada rol, separados por punto y coma (pueden ser DN).
    OIDC_GRUPOS_POR_ROL = {
        rol: {
            g.strip().casefold()
            for g in os.environ.get(f"OIDC_GRUPOS_{rol.name}", "").split(";")
            if g.strip()
        }
        for rol in Rol
    }
    if not any(OIDC_GRUPOS_POR_ROL[rol] for rol in DAN_ACCESO):
        raise ImproperlyConfigured("falta indicar qué grupos pueden entrar: OIDC_GRUPOS_USUARIO")
    # El valor de la reclamación acr que indica segundo factor, para pedirlo (acr_values) y comprobarlo cuando
    # «Configuración → Seguridad» lo exige. Con el Keycloak del perfil identidad: segundo-factor.
    OIDC_ACR_SEGUNDO_FACTOR = os.environ.get("OIDC_ACR_SEGUNDO_FACTOR", "").strip()
    AUTHENTICATION_BACKENDS.append("usuarios.oidc.AccesoOIDC")

# La sesión se borra al cerrar el navegador. `usuarios.sesion` aplica los límites configurados en la aplicación,
# que no pueden superar este.
SESSION_COOKIE_AGE = 24 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

# Proxies propios que hay delante de la aplicación: ver `nucleo.peticiones.direccion`.
PROXIES = int(os.environ.get("PROXIES", "") or (0 if DEBUG else 1))

LANGUAGE_CODE = "es"
TIME_ZONE = "Europe/Madrid"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = Path(os.environ.get("DIRECTORIO_ESTATICOS", BASE_DIR / "estaticos"))
if not DEBUG:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }

# Cifran el contenido de los trabajos. La primera es la vigente; las demás solo descifran lo anterior.
CLAVES_CIFRADO = lista("CLAVES_CIFRADO")

# --- Servicios externos

LITELLM_BASE_URL = os.environ.get("LITELLM_BASE_URL", "").rstrip("/")
LITELLM_CABECERAS = (
    {"Authorization": f"Bearer {clave}"} if (clave := os.environ.get("LITELLM_API_KEY")) else {}
)
# Autoridad de certificación de la organización, para las conexiones HTTPS salientes: la de un LiteLLM interno
# o la de un proxy que inspecciona el tráfico cifrado. Se añade a las públicas. El proxy se indica con las
# variables HTTPS_PROXY y NO_PROXY, que httpx lee directamente.
CERTIFICADO_CA = os.environ.get("CERTIFICADO_CA", "").strip()
if CERTIFICADO_CA and not Path(CERTIFICADO_CA).is_file():
    raise ImproperlyConfigured(f"CERTIFICADO_CA no es un fichero: {CERTIFICADO_CA}")

# Almacenamiento de objetos compatible con S3 (RustFS, MinIO, Ceph...) para el contenido cifrado de los
# documentos. Vacío: se guarda en PostgreSQL. El bucket no debe tener versionado ni bloqueo de objetos, para que
# lo borrado se borre de verdad (`manage.py preparar_almacen` lo comprueba).
ALMACEN_S3_URL = os.environ.get("ALMACEN_S3_URL", "").strip().rstrip("/")
ALMACEN_S3_BUCKET = os.environ.get("ALMACEN_S3_BUCKET", "").strip() or "anonimizador"
ALMACEN_S3_CLAVE = os.environ.get("ALMACEN_S3_CLAVE", "").strip()
ALMACEN_S3_SECRETO = os.environ.get("ALMACEN_S3_SECRETO", "").strip()
ALMACEN_S3_REGION = os.environ.get("ALMACEN_S3_REGION", "").strip() or "us-east-1"
if ALMACEN_S3_URL and not (ALMACEN_S3_CLAVE and ALMACEN_S3_SECRETO):
    raise ImproperlyConfigured("ALMACEN_S3_URL necesita ALMACEN_S3_CLAVE y ALMACEN_S3_SECRETO")
if ALMACEN_S3_URL and not ALMACEN_S3_URL.startswith(("http://", "https://")):
    raise ImproperlyConfigured("ALMACEN_S3_URL debe empezar por http:// o https://")

EMAIL_HOST = os.environ.get("SMTP_SERVIDOR", "")
EMAIL_HOST_USER = os.environ.get("SMTP_USUARIO", "")
EMAIL_HOST_PASSWORD = os.environ.get("SMTP_CLAVE", "")
EMAIL_USE_SSL = os.environ.get("SMTP_CIFRADO", "") == "ssl"
EMAIL_USE_TLS = os.environ.get("SMTP_CIFRADO", "") == "starttls"
EMAIL_PORT = int(
    os.environ.get("SMTP_PUERTO", "") or (465 if EMAIL_USE_SSL else 587 if EMAIL_USE_TLS else 25)
)
EMAIL_TIMEOUT = 10

# --- Redis y Celery

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "cache",
        "OPTIONS": {"socket_timeout": 5, "socket_connect_timeout": 5},
    }
}
CELERY_BROKER_URL = REDIS_URL
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Por Redis solo pasan identificadores: los resultados de las tareas se guardan en la base de datos.
CELERY_TASK_IGNORE_RESULT = True
CELERY_WORKER_HIJACK_ROOT_LOGGER = False  # usa LOGGING, que oculta los datos personales
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TIME_LIMIT = 2 * 3600
CELERY_WORKER_PREFETCH_MULTIPLIER = 1  # las tareas son largas: cada proceso toma solo la que va a hacer
CELERY_WORKER_MAX_TASKS_PER_CHILD = 50
CELERY_IMPORTS = ["trabajos.tareas"]
# La comprobación de los ficheros subidos va en su propia cola, para que no espere detrás de los documentos.
CELERY_TASK_ROUTES = {"trabajos.tareas.validar": {"queue": "entrada"}}
CELERY_BEAT_SCHEDULE = {
    "recuperar": {"task": "trabajos.tareas.recuperar", "schedule": 60},
    "caducar_correspondencias": {"task": "trabajos.tareas.caducar_correspondencias", "schedule": 3600},
    "caducar_trabajos": {"task": "trabajos.tareas.caducar_trabajos", "schedule": 600},
    "limpiar_temporales": {"task": "trabajos.tareas.limpiar_temporales", "schedule": 3600},
    "vaciar_papelera": {"task": "trabajos.tareas.vaciar_papelera", "schedule": 60},
}

# --- Seguridad: fuera de desarrollo se exige HTTPS, que termina en el proxy de la organización

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    # La supervisión puede consultarse dentro de la red de los contenedores, sin TLS. También el aviso de cierre
    # de sesión del Keycloak del perfil identidad, que llega firmado.
    SECURE_REDIRECT_EXEMPT = [r"^salud/$", r"^salud/servicios/$", r"^metricas/$", r"^acceso/oidc/cierre/$"]
    SECURE_HSTS_SECONDS = 365 * 24 * 3600
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
# Los subdominios y la lista de precarga de HSTS afectan a todo el dominio: los decide la organización.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

# Nivel de los logs. DEBUG es para diagnosticar un rato: incluye nombres de usuario y DN del directorio.
# En JSON, una línea por registro con su contexto (petición, tarea, documento): para Loki u otra plataforma.
try:
    NIVEL_LOGS = logs.nivel(os.environ.get("NIVEL_LOGS"))
    FORMATO_LOGS = logs.formato(os.environ.get("FORMATO_LOGS"))
except ValueError as e:
    raise ImproperlyConfigured(str(e)) from None
LOGGING = logs.configuracion(
    NIVEL_LOGS, periodicas={t["task"] for t in CELERY_BEAT_SCHEDULE.values()}, formato=FORMATO_LOGS
)
