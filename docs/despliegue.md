# Despliegue en producción

Guía para instalar, actualizar, vigilar y hacer copias de seguridad de la aplicación con Docker Compose en un servidor. Los manuales de uso están en [manual-usuario.md](manual-usuario.md) y [manual-administracion.md](manual-administracion.md).

## Requisitos

| Recurso | Mínimo | Recomendado para la carga prevista |
| --- | --- | --- |
| CPU | 2 núcleos | 4 núcleos |
| Memoria | 4 GB | 8 GB (12 GB con el antivirus) |
| Disco | 20 GB | 50 GB, más el espacio de las copias |
| Sistema | Linux con Docker Engine 24 o posterior y Docker Compose 2.24 o posterior | |

También hacen falta:

- un servidor LiteLLM con el modelo de detección, mejor sin razonamiento (ver «Elección del modelo»);
- un directorio LDAP o Active Directory;
- un nombre en el DNS y un certificado TLS para él;
- opcionalmente, un servidor de correo para los avisos.

Ver «Capacidad» para dimensionar.

## Instalación

1. Descarga el código de la versión que vas a instalar y entra en su carpeta:

   ```sh
   git clone https://github.com/bbaixauli/anonimizador-web.git && cd anonimizador-web
   git checkout <versión>
   ```

2. Crea `.env` a partir de `.env.example` y rellénalo. Los secretos se generan así:

   ```sh
   openssl rand -base64 48   # CLAVE_SECRETA
   openssl rand -hex 32      # CLAVES_CIFRADO y TOKEN_SUPERVISION
   openssl rand -hex 24      # POSTGRES_PASSWORD y POSTGRES_CLAVE_APP, distintas
   chmod 600 .env
   ```

   Pon en `HOSTS_PERMITIDOS` el nombre con el que se accede, en `URL_PUBLICA` la dirección completa (`https://…`) y las variables `LDAP_*` de tu directorio (ver el README). Todas las variables se explican en «Variables de entorno», al final de esta guía.

3. Coloca el certificado y su clave en `certificados/servidor.crt` y `certificados/servidor.key`. El certificado debe incluir la cadena intermedia. Si usas otra carpeta, indícala en `CERTIFICADOS`.

4. Arranca. La primera vez se construye la imagen, se crean las tablas y la cuenta de base de datos de la aplicación:

   ```sh
   docker compose -f compose.yaml --profile proxy up --build --detach --wait
   ```

5. Entra con una cuenta del grupo de administración y, en «Configuración → Modelo de lenguaje», elige el modelo de detección y pulsa «Comprobar la conexión». Hasta entonces no se puede procesar nada. La lista de modelos sale de LiteLLM; si no se puede obtener, se escribe el nombre.

6. Comprueba que todos los servicios funcionan (ver «Supervisión»):

   ```sh
   curl -H "Authorization: Bearer $TOKEN_SUPERVISION" http://127.0.0.1:8000/salud/servicios/
   ```

Usa siempre `-f compose.yaml`: sin esa opción se añade `compose.override.yaml`, que tiene los valores de desarrollo.

### Red corporativa

La aplicación solo se conecta por HTTP a LiteLLM. Si para llegar a él hay que pasar por un proxy, o si su certificado (o el de un proxy que inspecciona el tráfico cifrado) lo firma una autoridad de la organización, configúralo en `.env`:

| Variable | Para qué |
| --- | --- |
| `HTTPS_PROXY`, `HTTP_PROXY` | Proxy de salida: `http://proxy.empresa.es:3128`. Si pide usuario, `http://usuario:clave@proxy…` |
| `NO_PROXY` | Destinos que van directos, separados por comas: nombres (`litellm.interno`) o dominios (`.empresa.es`). Los servicios de la aplicación (`web`, `postgres`, `redis`, `clamav`, `rustfs`, `localhost`) ya están incluidos |
| `CERTIFICADO_CA` | Ruta del certificado de la autoridad de la organización, en PEM. Se añade a las autoridades públicas; no las sustituye. Con ella se admiten certificados a los que les falta alguna extensión que Python exige en modo estricto, como el identificador de la clave de la autoridad, habituales en las autoridades internas; la cadena, la firma, las fechas y el nombre del servidor se siguen comprobando |

Las mismas variables sirven para construir la imagen, que descarga los paquetes de Python y de Debian: `HTTPS_PROXY`, `HTTP_PROXY` y `NO_PROXY` se pasan a la construcción si existen, y `CERTIFICADO_CA` se añade a las autoridades del sistema para descargarlos. Si falta, uv falla con `invalid peer certificate: UnknownIssuer`. La autoridad solo se usa al construir: no queda en la imagen.

Si `CERTIFICADO_CA` está fuera de la carpeta del proyecto, la construcción pide permiso para leerla (`additional privileges requested: pass "--allow=fs.read=…"`). Contesta que sí, o déjala dentro de la carpeta del proyecto (por ejemplo, `CERTIFICADO_CA=./certificados/ca-organizacion.crt`). Sin terminal, como en una tarea programada, se puede dar el permiso con `BUILDX_BAKE_ENTITLEMENTS_FS=0` delante de la orden.

Si no se conoce la autoridad del proxy, pídela a quien lo administre. Para extraer la que presenta (la última de la cadena), y comprobar su huella con quien lo administre antes de usarla:

```sh
openssl s_client -showcerts -proxy proxy.empresa.es:3128 -connect pypi.org:443 -servername pypi.org </dev/null 2>/dev/null \
  | awk '/BEGIN CERT/{c=""} {c=c $0 "\n"} /END CERT/{u=c} END{printf "%s", u}' > ca-organizacion.crt
openssl x509 -in ca-organizacion.crt -noout -subject -issuer -fingerprint -sha256
```

Ojo: si Docker ya inyecta un proxy en los contenedores (`proxies` en `~/.docker/config.json`), las variables de `.env` lo sustituyen. Si LiteLLM es interno, inclúyelo en `NO_PROXY`.

El directorio LDAP no usa el proxy: su certificado se indica aparte, en `LDAP_CERTIFICADO_CA`.

### Diagnóstico

**Más detalle en los logs.** Pon `NIVEL_LOGS=DEBUG` en `.env`, aplica el cambio con `docker compose -f compose.yaml up --detach` y sigue los logs con `docker compose -f compose.yaml logs -f web worker`. Se añaden la búsqueda de cada persona en el directorio y las conexiones salientes (proxy, TLS). Incluye nombres de usuario y DN del directorio: vuelve a dejarlo vacío al terminar.

**Un servicio no arranca con `set: illegal option -` (o `$'\r': command not found`).** El código tiene finales de línea de Windows (CRLF): pasa si se descargó con Git configurado con `core.autocrlf=true` o se copió desde un equipo Windows. Los scripts que se montan en los contenedores, como `docker/rustfs/cuenta.sh`, no funcionan así. Desde que el repositorio incluye `.gitattributes`, Git los saca siempre con LF; para corregir una copia anterior, actualízala y vuelve a sacar los ficheros (no toca `.env` ni `secretos/`, que no están en el repositorio, pero sí descarta los cambios locales en los ficheros del repositorio):

```sh
git pull && git rm -r --cached --quiet . && git reset --hard --quiet
```

Si falla `rustfs-cuenta`, `migrar` se detiene con `create_bucket: InvalidAccessKeyId`: RustFS no conoce la cuenta de la aplicación porque no se ha creado. El log de `rustfs-cuenta` explica por qué.

**Una persona no puede entrar.** Este comando comprueba primero la configuración: que existen `LDAP_BASE_USUARIOS` y `LDAP_BASE_GRUPOS`, y que cada grupo de `LDAP_GRUPOS_*` existe, está dentro de `LDAP_BASE_GRUPOS` y cumple `LDAP_FILTRO_GRUPOS` (si no, nadie conseguiría ese rol). Después explica cómo ve el directorio a la persona: si la encuentra, en qué grupos está y qué roles le dan. Con `--clave` comprueba también su contraseña. No crea ninguna cuenta. El botón «Comprobar la conexión» de la administración hace las mismas comprobaciones de la configuración.

```sh
docker compose -f compose.yaml exec web python manage.py comprobar_ldap nombre.usuario --clave
```

| Mensaje en la pantalla de acceso | Causa habitual |
| --- | --- |
| «El usuario o la contraseña no son correctos» | La contraseña, o la búsqueda no encuentra a la persona. En Active Directory, `LDAP_ATRIBUTO_USUARIO=sAMAccountName`; si se entra con `usuario@dominio`, `LDAP_FILTRO_USUARIOS=(userPrincipalName=%(user)s)`. `LDAP_FILTRO_USUARIOS` sustituye a `LDAP_ATRIBUTO_USUARIO`: si se indica, debe buscar por ese atributo. Revisa también `LDAP_BASE_USUARIOS` |
| «No tiene permiso» | No está en ningún grupo de `LDAP_GRUPOS_*`. Si lo está a través de otro grupo, `LDAP_GRUPOS_ANIDADOS=1`. El grupo principal de Active Directory (Domain Users) no cuenta |
| «No se puede comprobar» | El directorio no responde, rechaza la cuenta de consulta o no existe una base de búsqueda (`NO_SUCH_OBJECT`: revisa `LDAP_BASE_USUARIOS` y `LDAP_BASE_GRUPOS`). El motivo está en el log, y el comando anterior y «Comprobar la conexión» lo explican |

**No hay conexión con LiteLLM.** El botón «Comprobar la conexión» de la sección «Modelo de lenguaje» de la administración y el log indican la causa:

| Causa | Qué revisar |
| --- | --- |
| No se encuentra el nombre del servidor (DNS) | El nombre de `LITELLM_BASE_URL`, o que haga falta el proxy |
| Conexión rechazada, tiempo agotado | La red, el cortafuegos o el proxy (`HTTPS_PROXY`, `NO_PROXY`) |
| Certificado no válido | `CERTIFICADO_CA`, con la autoridad que firma el certificado de LiteLLM o el del proxy |
| El proxy responde con un error | 407: faltan las credenciales del proxy; 403: el proxy no permite ese destino |

El botón pide la lista de modelos y, además, una respuesta corta al modelo de detección, con los mismos parámetros que el proceso, e indica cuánto tarda. Puede haber conexión y que la respuesta no llegue. También avisa si el modelo razona y si rechaza los parámetros adicionales: ver «Elección del modelo».

**Los documentos no avanzan.** Si se quedan «en proceso» sin errores en el log, casi siempre esperan al modelo: cada petición espera hasta «Tiempo máximo de cada petición» y se reintenta, así que un documento puede tardar más de 20 minutos en fallar. «Comprobar la conexión» lo detecta:

| Resultado | Qué revisar |
| --- | --- |
| El modelo de detección no responde a una petición de prueba | El proxy deja pasar la lista de modelos, pero no las respuestas (`NO_PROXY` si LiteLLM es interno), o el modelo no responde en LiteLLM |
| Responde con un error | El modelo configurado en LiteLLM o los permisos de la clave para ese modelo |
| Responde, pero tarda mucho | El modelo está cargando o saturado. Si es normal que tarde, aumenta «Tiempo máximo de cada petición» |
| Responde, pero el modelo razona | Quita el razonamiento con los parámetros adicionales que propone la comprobación, o elige otro modelo (ver «Elección del modelo») |

Si la prueba responde rápido y los documentos siguen sin avanzar, comprueba que el worker los recibe: `docker compose -f compose.yaml logs worker` debe mostrar una línea `received` por documento y una línea `HTTP Request: POST …/chat/completions` por petición al modelo.

**El proceso es lento.** Al terminar cada documento, el worker deja dos líneas en el log que dicen dónde se va el tiempo:

```text
detección: 12 peticiones, 0 reintentos, 9800 tokens de entrada y 1400 de salida (116 de media por petición, 0 de razonamiento); cada petición tarda 2.1 s de media y 3.4 s como máximo
tiempos del documento 7f3c…: 41.2 s en total: modelo 26.0 s, verificar 11.5 s, lectura 1.3 s, reglas 0.2 s, resto 2.2 s
```

Se ven con `docker compose -f compose.yaml logs worker | grep -E "detección:|tiempos del documento"`.

| Lo que se ve | Qué revisar |
| --- | --- |
| Muchos tokens de salida por petición (cientos) o «de razonamiento» mayor que 0 | El modelo razona. Además, el log avisa con «el modelo de detección razona». Ver «Elección del modelo» |
| Cada petición tarda mucho con pocos tokens | El servidor del modelo está saturado o lejos. Prueba con menos «Peticiones simultáneas por documento» |
| La mayor parte del tiempo en la lectura o la verificación | El OCR de las páginas escaneadas, que depende de la CPU (ver «Capacidad») |

### Elección del modelo

En «Configuración → Modelo de lenguaje», los modelos se eligen de la lista que ofrece LiteLLM. Si LiteLLM lo sabe (`/model/info`), la lista marca los que razonan («razona: lento») y, en el modelo con visión, los que leen imágenes. La lista se guarda un minuto y se vuelve a pedir al comprobar la conexión. Si no se puede obtener, por ejemplo porque la clave no tiene permiso para verla, se escribe el nombre. Si LiteLLM ofrece un único modelo, se propone; hay que guardar igualmente.

**Usa un modelo sin razonamiento para la detección.** Un modelo que razona genera muchos tokens antes de responder, y cada documento hace una petición por fragmento: el proceso pasa de segundos a minutos y la detección no mejora, porque es una tarea de extracción.

Muchos modelos permiten quitar o reducir el razonamiento con un parámetro de la petición. Se pone en «Parámetros adicionales del modelo de detección», en JSON, y se añade a cada petición. El modelo con visión tiene su propio campo, porque puede ser otro servidor.

| Modelo detrás de LiteLLM | Parámetros adicionales |
| --- | --- |
| OpenAI con razonamiento (gpt-5, serie o) | `{"reasoning_effort": "minimal"}`, o `"none"` en los más recientes |
| Gemini 2.5 Flash | `{"reasoning_effort": "disable"}` |
| Qwen3 y similares en vLLM | `{"chat_template_kwargs": {"enable_thinking": false}}` |
| Qwen3 y similares en Ollama | `{"think": false}` |
| Claude | Nada: no razona salvo que se le pida |
| Modelos que solo razonan (DeepSeek-R1, Gemini 2.5 Pro…) | No se puede quitar: elige otro modelo |

No hace falta acertar: «Comprobar la conexión» detecta si el modelo razona y prueba estas opciones. Si alguna lo quita, indica cuál poner; si solo lo reduce, la que más; si ninguna, recomienda otro modelo. El razonamiento se detecta por:

- los tokens de razonamiento que indica la respuesta;
- el razonamiento devuelto junto a la respuesta (`reasoning_content` o `<think>`);
- o una respuesta desproporcionada: más de 50 tokens para responder «OK».

La comprobación también avisa si el modelo rechaza los parámetros adicionales: repite la petición sin ellos y, si así responde, lo dice. Puede tardar unos minutos si el modelo es lento: cada prueba espera como mucho 60 segundos.

Más cosas sobre los parámetros adicionales:

- No pueden cambiar lo que pone la aplicación (`model`, `messages`, `response_format`, `stream`, `n`, `tools`…).
- Sí pueden cambiar la temperatura, que por defecto es 0: algunos modelos con razonamiento solo admiten `{"temperature": 1}`.
- Se fijan en cada trabajo al enviarlo, como el resto de la configuración del modelo.
- Si LiteLLM descarta en silencio los parámetros que no entiende (`drop_params: true`), la comprobación lo detecta, porque el modelo sigue razonando.

**Alternativa: configurarlo en LiteLLM.** Quien administra LiteLLM puede fijar el parámetro en el modelo, en el `config.yaml` del proxy. Así vale para cualquier aplicación que lo use, y aquí no hace falta poner nada:

```yaml
model_list:
  - model_name: deteccion
    litellm_params:
      model: hosted_vllm/Qwen/Qwen3-32B
      api_base: http://vllm:8000/v1
      extra_body:
        chat_template_kwargs:
          enable_thinking: false
```

### Acceso con OpenID Connect

Además del directorio LDAP, o en su lugar, se puede entrar con el proveedor de identidad de la organización (Keycloak, AD FS, Entra ID…) con OpenID Connect. La aplicación no ve la contraseña: el proveedor la comprueba, con el segundo factor si lo exige, y dice a qué grupos pertenece la cuenta.

Lo que aparece en la página de acceso depende de lo configurado: con `LDAP_SERVIDOR`, el formulario de usuario y contraseña; con `OIDC_EMISOR`, el botón «Entrar con la cuenta de la organización»; con los dos, ambos. `LDAP_ACCESO=0` quita el formulario aunque haya directorio, cuando solo lo usa Keycloak (ver «Keycloak incluido»). La cuenta de emergencia (`ACCESO_LOCAL`) siempre entra con el formulario.

Si la organización no tiene proveedor, el perfil `identidad` incluye uno: ver «Keycloak incluido».

1. Registra en el proveedor un cliente confidencial con el flujo *authorization code* y la dirección de vuelta `https://<servidor>/acceso/oidc/vuelta/` (la de `URL_PUBLICA`, si está). Para cerrar la sesión, permite volver a `https://<servidor>/acceso/` tras salir (*post logout redirect URI*) y, si el proveedor lo admite, indica `https://<servidor>/acceso/oidc/cierre/` como dirección de cierre de sesión por canal trasero (*back-channel logout URL*).
2. Haz que el token incluya una reclamación con los grupos de la cuenta (`groups` por defecto) y otra con su nombre (`preferred_username`).
3. En `.env`: `OIDC_EMISOR` (la dirección que publica `/.well-known/openid-configuration`), `OIDC_CLIENTE`, `OIDC_SECRETO` y los grupos de cada rol en `OIDC_GRUPOS_*`, con los valores tal como llegan en la reclamación.
4. Comprueba la conexión en «Configuración → Seguridad».

Con cada proveedor:

- **Keycloak** conectado al Directorio Activo: *User Federation* LDAP con un *group-ldap-mapper*, y en el cliente un *Group Membership mapper* con la reclamación `groups` sin la ruta completa. `OIDC_GRUPOS_*` lleva los nombres de los grupos.
- **AD FS**: una regla que emita los grupos (por ejemplo, «Token-Groups - Unqualified Names») en la reclamación `groups`, y el nombre en `preferred_username` (o `OIDC_RECLAMACION_USUARIO=upn`).
- **Entra ID**: en el registro de la aplicación, «groups claim» con los identificadores de los grupos, que son los valores de `OIDC_GRUPOS_*`; `OIDC_RECLAMACION_USUARIO=preferred_username` da el UPN.

Las cuentas se enlazan por el nombre la primera vez: si la persona ya entraba con el directorio, conserva sus trabajos y tokens si el proveedor da el mismo nombre (en Active Directory, el `sAMAccountName`, no el UPN completo, salvo que `LDAP_ATRIBUTO_USUARIO` también sea el UPN). Desde entonces se reconoce por su identificador en el proveedor, aunque cambie de nombre. Los roles se actualizan en cada entrada; la duración máxima de la sesión («Configuración → Seguridad») obliga a volver a entrar y aplica así las bajas.

Al salir de la aplicación se cierra también la sesión en el proveedor; si no, el botón volvería a entrar sin pedir nada. Y al revés: si el proveedor avisa de que la sesión se ha cerrado allí (la persona ha salido desde otra aplicación, o un administrador ha cerrado sus sesiones), las sesiones abiertas en la aplicación terminan en la siguiente petición. Para ello el proveedor debe poder llegar a `/acceso/oidc/cierre/` en el proxy.

Los tokens de la API de una cuenta del proveedor no se pueden comprobar en ningún directorio fuera de la entrada: dejan de funcionar (con el error `acceso_por_renovar`) si la persona pasa más de 30 días sin entrar en la aplicación, y vuelven a funcionar en cuanto entra. El plazo se cambia en «Configuración → API».

Las entradas, rechazos y fallos quedan en la auditoría con `canal=oidc`, y los cierres avisados por el proveedor, como salidas con `motivo=aviso_del_proveedor`. Si el proveedor no responde, el log lo dice con `el proveedor OpenID Connect no está disponible`.

#### Segundo factor

La aplicación no tiene segundo factor propio: lo pide el proveedor. «Configuración → Seguridad → Segundo factor» indica a quién se le exige: a nadie, a todas las cuentas o solo a administración y auditoría. Para comprobarlo, la aplicación pide al proveedor ese nivel de autenticación (`acr_values`) y verifica que el token lo trae en la reclamación `acr`. `OIDC_ACR_SEGUNDO_FACTOR` es el valor que lo indica: `segundo-factor` con el Keycloak incluido; con otro proveedor, el que tenga configurado.

- Con «solo administración y auditoría», la persona entra primero con su contraseña. Si tiene uno de esos roles, la aplicación la devuelve al proveedor, que le pide solo el código.
- A quien se le exige no puede entrar con el formulario del directorio: se le indica que use «Entrar con la cuenta de la organización».
- La cuenta de emergencia (`ACCESO_LOCAL`) no lo usa: es para cuando falla todo lo demás. Guarda su contraseña como un secreto.
- El rechazo queda en la auditoría con `motivo=sin_segundo_factor` (proveedor) o `motivo=segundo_factor` (formulario).

En desarrollo, `docker compose --profile identidad up` arranca el Keycloak incluido, conectado al directorio de prueba, en `http://keycloak.localhost:8080/identidad/` (administración: `admin` / `desarrollo`). Para usarlo, pon en `.env` `OIDC_EMISOR=http://keycloak.localhost:8080/identidad/realms/anonimizador`; el resto de valores ya están en `compose.override.yaml`.

### Keycloak incluido

El perfil `identidad` arranca Keycloak 26 conectado al Directorio Activo, para las instalaciones que no tienen un proveedor propio y quieren entrar con OpenID Connect, por ejemplo para usar un segundo factor. Queda en `https://<servidor>/identidad/`, detrás del proxy del perfil `proxy`, con su base de datos en el mismo PostgreSQL (`keycloak`, con su propia cuenta, que no puede entrar en la de la aplicación). Necesita aproximadamente 1 GB más de memoria.

Usa la plantilla `docker/keycloak/anonimizador.json`, configurada con las mismas variables `LDAP_*` del directorio:

- **federación** de solo lectura con el directorio, con sus grupos (`LDAP_BASE_GRUPOS`) y, con `LDAP_GRUPOS_ANIDADOS=1`, los anidados. `IDENTIDAD_DIRECTORIO` indica si es un Directorio Activo (`ad`, por defecto) u OpenLDAP. Para LDAPS con la autoridad de la organización, `LDAP_CERTIFICADO_CA` o `CERTIFICADO_CA`;
- **cliente** de la aplicación (`OIDC_CLIENTE`, `OIDC_SECRETO`), con PKCE, la vuelta a `URL_PUBLICA`, el cierre de sesión en los dos sentidos y la reclamación `groups` con los nombres de los grupos;
- **cliente** de Grafana (`grafana`, `GRAFANA_OIDC_SECRETO`), para el perfil `supervision`;
- **flujo de acceso por niveles**: la contraseña del directorio y, si la aplicación lo pide, el código de una aplicación de autenticación (TOTP), que se da de alta la primera vez. `acr` vale `contrasena` o `segundo-factor`;
- límite de intentos (5, con espera creciente hasta 15 minutos), sesiones de 10 horas como máximo y 1 hora sin actividad, y registro de eventos de acceso y de administración durante 90 días.

Para usarlo:

1. En `.env`, además de lo del directorio:

   ```sh
   URL_PUBLICA=https://anonimizador.ejemplo.es
   KEYCLOAK_BD_CLAVE=<openssl rand -hex 24>
   IDENTIDAD_ADMIN_CLAVE=<openssl rand -hex 24>
   OIDC_EMISOR=https://anonimizador.ejemplo.es/identidad/realms/anonimizador
   OIDC_CLIENTE=anonimizador
   OIDC_SECRETO=<openssl rand -hex 32>
   OIDC_GRUPOS_USUARIO=anonimizador-usuarios     # nombres (cn) de los grupos, no DN
   OIDC_GRUPOS_ADMINISTRADOR=anonimizador-administradores
   OIDC_GRUPOS_AUDITOR=anonimizador-auditores
   OIDC_GRUPOS_CORRESPONDENCIAS=anonimizador-correspondencias
   OIDC_ACR_SEGUNDO_FACTOR=segundo-factor
   LDAP_ACCESO=0                                 # sin el formulario del directorio en la aplicación
   ```

2. Arranca con el perfil: `docker compose -f compose.yaml --profile proxy --profile identidad up --build --detach --wait`. La primera vez crea el realm `anonimizador`; tarda un par de minutos.
3. Entra en `https://<servidor>/identidad/admin/` con `admin` y `IDENTIDAD_ADMIN_CLAVE`. Es una cuenta temporal: crea en el realm `master` una cuenta de administración propia, con segundo factor, y borra la temporal. Quita después `IDENTIDAD_ADMIN_CLAVE` de `.env`.
4. En el realm `anonimizador`, «User federation → directorio → Test connection» y «Test authentication» comprueban el directorio.
5. Elige a quién se exige el segundo factor en «Configuración → Seguridad» de la aplicación.

La aplicación llega al proveedor por su dirección pública (`OIDC_EMISOR`): el servidor debe resolver su propio nombre y, tras un proxy de salida, incluirlo en `NO_PROXY`. Su certificado debe ser de una autoridad en la que confíe (`CERTIFICADO_CA`). Keycloak avisa de los cierres de sesión directamente a `web:8000`, sin pasar por el proxy.

La consola de administración (`/identidad/admin/`) y el realm `master` solo responden desde `RED_ADMINISTRACION_IDENTIDAD` (por defecto, desde cualquier sitio). Limítala a la red de administración, por ejemplo `10.1.2.0/24`.

La plantilla se aplica **solo la primera vez**. Para cambiar después el directorio, los clientes o las políticas, usa la consola de administración: lo que cambies en `.env` ya no llega a Keycloak. Si se cambia `OIDC_SECRETO`, cámbialo también en «Clients → anonimizador → Credentials».

**Kerberos** (entrar sin escribir la contraseña desde equipos del dominio), opcional:

1. crea en el Directorio Activo la cuenta de servicio y el SPN `HTTP/<servidor>@<REINO>`, y exporta su *keytab*;
2. móntalo en el contenedor (por ejemplo, en `compose.override.yaml` del servidor, `./kerberos.keytab:/opt/keycloak/kerberos.keytab:ro`);
3. en «User federation → directorio → Kerberos integration», activa «Allow Kerberos authentication» con el reino, el SPN y la ruta del *keytab*;
4. en «Authentication → acceso», cambia «Kerberos» de *Disabled* a *Alternative*;
5. configura los navegadores para que negocien con `https://<servidor>` (en Windows, la zona de intranet local).

Kerberos no está probado en el entorno de desarrollo del proyecto. Después de activarlo, comprueba con una cuenta a la que se exija el segundo factor que Keycloak lo sigue pidiendo. En cualquier caso, la aplicación comprueba `acr` en cada entrada: una configuración incorrecta puede impedir la entrada, pero no saltarse el segundo factor.

**Actualización**: la imagen va fijada a una versión menor (`quay.io/keycloak/keycloak:26.8`) y se actualiza con el resto (ver «Actualización»). Al arrancar una versión nueva, Keycloak migra su base de datos: haz antes la copia de seguridad, que ya la incluye. Lee las notas de la versión antes de cambiar de versión mayor.

### Proxy TLS

El perfil `proxy` arranca nginx sin privilegios delante de la aplicación. Escucha en el 443, redirige el 80 a HTTPS y acepta solo TLS 1.2 y 1.3 con cifrados con secreto perfecto hacia adelante. La aplicación añade HSTS, la política de contenido y las demás cabeceras de seguridad.

| Variable | Por defecto | Uso |
| --- | --- | --- |
| `CERTIFICADOS` | `./certificados` | Carpeta con `servidor.crt` y `servidor.key` |
| `PUERTO_HTTPS`, `PUERTO_HTTP` | 443, 80 | Puertos del servidor. Se puede indicar también la dirección: `127.0.0.1:9443`. Con otro puerto, la dirección lo lleva (`https://anonimizador.ejemplo.es:9443`), también en `URL_PUBLICA`, y la redirección desde HTTP lo añade |
| `PETICION_MAXIMA` | `5g` | Tamaño máximo de una petición. Debe ser, como mínimo, el número de documentos por lote multiplicado por el tamaño máximo de cada uno |

Si la organización ya tiene un proxy o un balanceador, omite `--profile proxy` y configúralo para que:

- dirija el tráfico a `127.0.0.1:8000`;
- **sobrescriba siempre** `X-Forwarded-Proto` y `X-Forwarded-For`, sin añadir a lo que envíe el cliente. Si hay varios proxies encadenados, indica cuántos en `PROXIES`;
- pase la cabecera `Host` tal como llega, con el puerto si no es el 443 (en nginx, `$http_host` y no `$host`): si no, los formularios fallan con «Origin checking failed» en el log;
- admita peticiones de `PETICION_MAXIMA` y espere al menos 300 segundos la respuesta;
- no publique `/metricas/` ni `/salud/servicios/`.

Para renovar el certificado, sustituye los ficheros y ejecuta `docker compose -f compose.yaml --profile proxy restart proxy`.

### Almacenamiento de objetos

Por defecto, el contenido cifrado de los documentos (originales, resultados y lo que hay entre medias) se guarda en PostgreSQL. Con lotes grandes, eso hace crecer mucho la base de datos, sus copias y el tiempo de restaurarlas. Para evitarlo se puede guardar en un almacenamiento de objetos compatible con S3. En la base de datos queda solo una referencia a cada objeto; las tablas de correspondencias, la auditoría y la configuración siguen en PostgreSQL.

Hay dos formas:

- **RustFS en el mismo servidor**, incluido en el `compose.yaml` con el perfil `almacen`. Basta para una instalación de un solo servidor. En `.env`:

  ```sh
  ALMACEN_S3_URL=http://rustfs:9000
  ALMACEN_S3_CLAVE=anonimizador
  ALMACEN_S3_SECRETO=<openssl rand -hex 32>
  RUSTFS_RAIZ_CLAVE=administracion
  RUSTFS_RAIZ_SECRETO=<openssl rand -hex 32>
  ```

  Y arranca con los dos perfiles: `docker compose -f compose.yaml --profile proxy --profile almacen up --build --detach --wait`. RustFS está en la red interna, sin puertos publicados, y guarda los datos en el volumen `rustfs`.

  La aplicación no usa la cuenta raíz de RustFS (`RUSTFS_RAIZ_*`). Antes de migrar, el servicio `rustfs-cuenta` crea con ella la cuenta de la aplicación, con permiso solo para preparar su bucket y guardar, leer, listar y borrar sus objetos. No puede activar el versionado ni el bloqueo de objetos, ni borrar el bucket o entrar en otros. Para cambiar el secreto de la aplicación, cámbialo en `.env` y vuelve a arrancar. Sin `RUSTFS_RAIZ_*`, la aplicación usa la cuenta raíz, como en las versiones anteriores, y el log de `rustfs-cuenta` lo avisa. Para separarlas en una instalación que ya funciona, añade las dos variables y vuelve a arrancar: la raíz pasa a ser la nueva y la cuenta de la aplicación conserva su clave.

  Con los secretos en ficheros (ver «Secretos en ficheros»), la cuenta raíz es obligatoria: su secreto va en `secretos/rustfs_raiz_secreto`.

- **Un almacenamiento de la organización** (RustFS, MinIO, Ceph, NetApp StorageGRID…). Indica su dirección en `ALMACEN_S3_URL`, con `https://`: la conexión sale de la red interna. Si su certificado lo firma la autoridad de la organización, indícala en `CERTIFICADO_CA`. Se usan direcciones de tipo ruta (`https://servidor/bucket/objeto`).

Requisitos del bucket (`ALMACEN_S3_BUCKET`, por defecto `anonimizador`):

- **Sin versionado y sin bloqueo de objetos.** Con ellos, lo que la aplicación borra seguiría guardado. La aplicación no arranca si los detecta.
- **Solo para esta aplicación.** Lo que no esté en la base de datos se borra (ver más abajo).
- La cuenta necesita leer, escribir, listar y borrar objetos en el bucket. Al migrar, `preparar_almacen` crea el bucket si no existe y le pone una regla que borra todo objeto de más de 32 días (más que la retención máxima de un resultado), por si algo se escapara del borrado normal. Si la cuenta no puede crear el bucket ni cambiar su ciclo de vida, haz tú esas dos cosas y dale permiso para consultar su configuración.

Los objetos van cifrados por la aplicación, con las mismas `CLAVES_CIFRADO`, y con un nombre aleatorio que no dice de qué documento son: quien acceda al bucket no puede leerlos. No hace falta cifrado del lado del servidor, aunque se puede activar.

**Cómo se borra.** Al borrar un contenido (porque termina, caduca o la persona lo borra), la base de datos apunta su objeto en una papelera, en la misma transacción. La tarea `vaciar_papelera` los borra del almacén cada minuto. Si el almacén no responde, se reintenta, y si un objeto lleva más de una hora pendiente aparece una línea `ALERTA` en el log. Cada hora, `limpiar_temporales` borra también los objetos que no estén en la base de datos, como los que se subieron en una operación que no llegó a terminar.

**Si el almacén no responde**, no se pueden subir ni descargar documentos: la web muestra «Servicio no disponible» (503) y la API responde 503 con el código `almacen_no_disponible`. Los documentos que se estén procesando vuelven a la cola y se reintentan. Al volver, todo sigue donde estaba.

**Activarlo en una instalación en uso.** El contenido que ya existe se queda en PostgreSQL hasta que caduque; el nuevo va al almacén. No hace falta migrar nada. No quites `ALMACEN_S3_URL` mientras haya contenido en el almacén: no se podría leer hasta que la vuelvas a poner. La métrica `anonimizador_contenido_bytes` indica cuánto hay en cada sitio.

### Secretos en ficheros

Por defecto, los secretos van en `.env`. Para que no estén ahí ni en la configuración de los contenedores (`docker inspect`), se pueden guardar en ficheros como secretos de Docker, con `compose.secretos.yaml`:

1. Crea la carpeta `secretos/` junto a `compose.yaml` y un fichero por secreto, con el nombre de la variable en minúsculas:

   ```sh
   mkdir -m 700 secretos && cd secretos
   openssl rand -base64 48 > clave_secreta
   openssl rand -hex 32 > claves_cifrado        # para renovarla: nueva,anterior
   openssl rand -hex 24 > postgres_password
   openssl rand -hex 24 > postgres_clave_app
   openssl rand -hex 32 > token_supervision
   printf '%s' 'clave de la cuenta de consulta' > ldap_clave
   printf '%s' 'clave de LiteLLM' > litellm_api_key
   touch smtp_clave almacen_s3_secreto            # vacíos si no usas correo o almacenamiento de objetos
   touch rustfs_raiz_secreto                      # con el perfil almacen: openssl rand -hex 32 > rustfs_raiz_secreto
   touch oidc_secreto                             # con OpenID Connect: el secreto del cliente
   touch keycloak_bd_clave identidad_admin_clave grafana_oidc_secreto   # con el perfil identidad: openssl rand -hex 24 > …
   chmod 644 * && cd ..
   ```

   Los ficheros deben poder leerlos los contenedores, que funcionan con otros usuarios: los protege la carpeta, que solo puede abrir quien administra el servidor. Un fichero vacío equivale a no indicar ese secreto. Del contenido solo se quita el salto de línea final.

2. Quita esas variables de `.env`. Si una está en los dos sitios, la aplicación no arranca.

3. Añade `-f compose.secretos.yaml` a todas las órdenes, también a las de las copias (`COMPOSE`):

   ```sh
   docker compose -f compose.yaml -f compose.secretos.yaml --profile proxy up --build --detach --wait
   COMPOSE="docker compose -f compose.yaml -f compose.secretos.yaml" ./docker/copias/copiar.sh /copias
   ```

La aplicación lee `NOMBRE_FILE` para cada secreto: `CLAVE_SECRETA`, `CLAVES_CIFRADO`, `POSTGRES_PASSWORD`, `POSTGRES_CLAVE_APP`, `LDAP_CLAVE`, `OIDC_SECRETO`, `KEYCLOAK_BD_CLAVE`, `LITELLM_API_KEY`, `SMTP_CLAVE`, `TOKEN_SUPERVISION` y `ALMACEN_S3_SECRETO`. PostgreSQL y RustFS leen sus propias variables `*_FILE`, y Keycloak, las suyas (`docker/keycloak/arrancar.sh`). Para cambiar un secreto, sustituye el fichero y vuelve a arrancar. Para `POSTGRES_PASSWORD`, cambia además la clave en la base de datos. La integración continua instala el servidor con los secretos en ficheros en cada cambio.

### Seguridad de los contenedores

- Todos los contenedores de la aplicación y el proxy funcionan sin privilegios: sin capacidades (`cap_drop: ALL`), sin poder ganar privilegios (`no-new-privileges`) y con el sistema de ficheros de solo lectura.
- La aplicación funciona con un usuario sin privilegios (uid 10001).
- PostgreSQL, Redis y RustFS están en una red interna, sin salida al exterior, y no publican ningún puerto. RustFS también funciona sin capacidades y con el sistema de ficheros de solo lectura, con la consola web desactivada.
- La aplicación se conecta a la base de datos con una cuenta que no puede modificar ni borrar la auditoría.

## Actualización

1. Lee las notas de la versión y haz una copia de seguridad (ver más abajo).
2. Descarga la versión nueva y vuelve a arrancar. Las migraciones se aplican solas antes de que arranque la aplicación:

   ```sh
   git fetch && git checkout <versión>
   docker compose -f compose.yaml --profile proxy up --build --detach --wait
   ```

3. Comprueba `/salud/servicios/`.

Los trabajos en curso no se pierden. Un documento que estuviera procesándose vuelve a la cola en un par de minutos y empieza de nuevo.

Reconstruye la imagen (`--build --pull`) al menos una vez al mes, aunque no cambie la versión, para incorporar las actualizaciones de seguridad del sistema base. La integración continua analiza la imagen con Trivy y falla si encuentra vulnerabilidades altas o críticas con solución publicada.

## Copias de seguridad

Solo hace falta copiar la base de datos. Redis contiene la cola, que la aplicación reconstruye sola. Los secretos de `.env` no forman parte de la copia.

Si se usa almacenamiento de objetos, **no se copia el bucket**: solo contiene documentos que caducan en horas o días, y una copia los conservaría más de lo previsto. Tampoco actives en él el versionado ni la replicación con retención. Una copia restaurada puede apuntar a objetos que ya se han borrado: esos documentos se tratan como caducados («El contenido del documento ya no está disponible»), sin afectar al resto.

```sh
./docker/copias/copiar.sh /ruta/de/las/copias     # crea anonimizador-AAAAMMDD-HHMMSS.dump
```

Con el perfil `identidad`, crea también `keycloak-AAAAMMDD-HHMMSS.dump`, con las cuentas, su segundo factor, la configuración del realm y sus eventos.

Prográmalo, por ejemplo cada noche, con cron:

```cron
30 2 * * * cd /opt/anonimizador-web && ./docker/copias/copiar.sh /copias && find /copias -name '*.dump' -mtime +30 -delete
```

Ten en cuenta lo explicado en el README («Retención y copias de seguridad»):

- guarda `CLAVES_CIFRADO` aparte de las copias;
- conserva las copias el menor tiempo posible;
- sin esas claves, una copia no permite leer ningún contenido.

### Restauración

```sh
./docker/copias/restaurar.sh /copias/anonimizador-AAAAMMDD-HHMMSS.dump
```

El script:

1. detiene la aplicación;
2. sustituye **todos** los datos por los de la copia;
3. aplica las migraciones y los permisos de la cuenta de la aplicación;
4. borra lo que ha caducado desde que se hizo la copia;
5. vuelve a arrancar.

Necesita las mismas `CLAVES_CIFRADO` que había al hacer la copia. Si las claves se han renovado después, conserva también la anterior en la lista.

La integración continua prueba en cada cambio que una copia se restaura en una instalación nueva y que los datos cifrados se siguen leyendo.

La copia de Keycloak se restaura aparte, solo si hace falta:

```sh
docker compose -f compose.yaml stop keycloak
docker compose -f compose.yaml exec -T postgres sh -c 'dropdb --username=anonimizador --force keycloak && createdb --username=anonimizador --owner=keycloak keycloak'
docker compose -f compose.yaml exec -T postgres pg_restore --username=anonimizador --dbname=keycloak --no-owner --role=keycloak --exit-on-error < /copias/keycloak-AAAAMMDD-HHMMSS.dump
docker compose -f compose.yaml --profile proxy --profile identidad up --detach --wait
```

## Supervisión

| Dirección | Para qué | Acceso |
| --- | --- | --- |
| `/salud/` | Comprobación básica de que la aplicación responde y llega a la base de datos y a Redis. La usa Docker | Pública |
| `/salud/servicios/` | Estado de cada servicio. Responde 503 si alguno falla | Con `TOKEN_SUPERVISION` |
| `/metricas/` | Métricas en el formato de Prometheus | Con `TOKEN_SUPERVISION` |

Las dos últimas solo responden con la cabecera `Authorization: Bearer <TOKEN_SUPERVISION>`. Sin ese token configurado no responden, y el proxy no las publica. Consúltalas desde la red de los contenedores o en `127.0.0.1:8000`.

`/salud/servicios/` comprueba:

- la base de datos y Redis;
- las tareas: el planificador y algún worker han funcionado en los últimos 3 minutos;
- que quede al menos 1 GB libre en la carpeta temporal;
- que el modelo esté configurado;
- el antivirus, si se usa;
- el almacenamiento de objetos, si se usa.

No muestra el motivo de un fallo, que va al log.

### Métricas

Todas son cifras: no incluyen contenido, nombres de fichero ni nombres de persona.

| Métrica | Tipo | Significado |
| --- | --- | --- |
| `anonimizador_componente_correcto{componente}` | gauge | 1 si el servicio funciona |
| `anonimizador_documentos_pendientes{estado}` | gauge | Documentos en espera y en proceso |
| `anonimizador_trabajos_activos` | gauge | Trabajos en espera o en proceso |
| `anonimizador_espera_maxima_segundos` | gauge | Lo que lleva en la cola de tareas el documento que más espera. Los documentos de un lote entran en ella poco a poco, por el reparto justo |
| `anonimizador_documentos_terminados_total` | counter | Documentos terminados correctamente |
| `anonimizador_documentos_fallidos_total{error}` | counter | Documentos fallidos, por código de error |
| `anonimizador_paginas_total` | counter | Páginas procesadas |
| `anonimizador_proceso_segundos_total` | counter | Tiempo total de proceso |
| `anonimizador_tokens_modelo_total{tipo}` | counter | Tokens del modelo, de entrada y de salida |
| `anonimizador_cola_mensajes{cola}` | gauge | Mensajes esperando en cada cola de Celery: `celery` (proceso de los documentos) y `entrada` (comprobación de los ficheros subidos) |
| `anonimizador_cola_espera_segundos` | summary | Espera de cada documento en la cola hasta que empieza su proceso |
| `anonimizador_fase_segundos{fase}` | summary | Duración de cada fase del proceso (lectura, OCR, modelo, verificación…; `total`: el documento entero) |
| `anonimizador_modelo_peticiones_total{uso,resultado}` | counter | Peticiones a LiteLLM, de la detección o de la visión, por resultado: `correcta`, `limitada` (429), `error_servidor`, `rechazada` o `sin_conexion` |
| `anonimizador_modelo_peticion_segundos{uso,resultado}` | summary | Duración de esas peticiones |
| `anonimizador_modelo_peticiones_en_curso` | gauge | Peticiones a LiteLLM en curso, si se limitan las simultáneas |
| `anonimizador_modelo_turno_segundos` | summary | Espera hasta que queda libre una petición a LiteLLM, si se limitan las simultáneas |
| `anonimizador_validacion_segundos` | summary | Duración de la comprobación de cada fichero subido (antivirus y análisis aislado) |
| `anonimizador_ficheros_rechazados_total{motivo}` | counter | Ficheros rechazados al comprobarlos, por motivo |
| `anonimizador_contenido_bytes{sitio}` | gauge | Tamaño cifrado del contenido de los documentos, en la base de datos (`bd`) o en el almacenamiento de objetos (`almacen`) |
| `anonimizador_almacen_por_borrar` | gauge | Objetos del almacenamiento cuyo contenido se ha borrado y que todavía no se han borrado de él. Debe volver a 0 en un minuto |

Un resumen (`summary`) publica la suma (`_sum`) y el número (`_count`): la media de un periodo es `rate(…_sum[5m]) / rate(…_count[5m])`. Los contadores que suman varios procesos (los resúmenes, las peticiones al modelo y los rechazos) se guardan en Redis: si se vacía, vuelven a empezar, como al reiniciar cualquier contador de Prometheus.

Ejemplo de configuración de Prometheus:

```yaml
scrape_configs:
  - job_name: anonimizador
    metrics_path: /metricas/
    authorization: { credentials_file: /etc/prometheus/token-anonimizador }
    static_configs: [{ targets: ["anonimizador.interno:8000"] }]
```

### Alertas

Las reglas de [alertas.yml](alertas.yml) avisan de:

- un servicio caído;
- una cola que no avanza;
- más de un 10 % de documentos fallidos en una hora;
- documentos que no superan la verificación, si está configurada para no entregarlos. Con la opción por defecto se entregan con el aviso `datos_restantes` y no cuentan como fallidos;
- LiteLLM rechaza peticiones por exceso (429): conviene limitar las simultáneas (ver «Capacidad»);
- la comprobación de los ficheros subidos se acumula;
- el almacenamiento de objetos no consigue borrar lo que debe.

Además, vigila en el log las líneas con `ALERTA`, que indican un borrado que ha fallado (ver el README), y los avisos de LDAP sin cifrar.

### Logs

Los logs se escriben en la salida estándar de cada contenedor (`docker compose -f compose.yaml logs`). No contienen textos ni datos de los documentos: de las excepciones solo se escribe el tipo y dónde se produjo, nunca el mensaje.

Cada línea empieza por la hora con su zona, el nivel y el componente. Lo que conviene vigilar:

| Línea | Qué indica |
|---|---|
| `ALERTA` | Un borrado que ha fallado: hay que intervenir |
| `ERROR` | Un servicio no disponible o un fallo inesperado, con su traza |
| `WARNING auditoria.registro: <operación> rechazado (registro N) motivo=…` | Una operación rechazada o con error: entrada fallida, acceso denegado, fichero rechazado (con `amenaza=` si es un virus), límite de uso superado. El usuario y la dirección IP están en el registro N de la auditoría, no en el log |
| `WARNING trabajos.tareas: falla el documento …: <código>` | Un documento que no se ha podido tratar. Si el fallo es de la aplicación y no del documento, la línea anterior, `motor.aislado: falla <función> en el proceso aislado`, lleva la traza |
| `WARNING django.security.DisallowedHost` | Una petición con un nombre de servidor que no está en `HOSTS_PERMITIDOS`. Suelen ser robots; si son personas, falta un nombre |

Con `FORMATO_LOGS=json`, cada registro es una línea JSON con `hora`, `nivel`, `origen`, `mensaje`, `traza` (si hay una excepción) y el contexto: `peticion`, el identificador que pone el proxy (el último campo de su línea de acceso, y la cabecera `X-Request-ID` de la respuesta); `tarea` e `id_tarea` en el worker; y `documento`. Una tarea encolada por una petición lleva su `peticion`, así que se puede seguir un envío desde el proxy hasta el último documento. Es el formato para una plataforma de logs como Loki (ver «Supervisión con Grafana y Loki»): `{servicio="worker"} | json | documento="…"`.

Las peticiones se registran dos veces: el proxy anota la dirección IP de origen y `web` (`gunicorn.access`), el método, la ruta, la respuesta, el tamaño y la duración. Ninguno anota los parámetros de la dirección ni la página de procedencia, que pueden llevar el nombre de una persona. Tampoco se registran las comprobaciones de salud ni las tareas periódicas que terminan bien: solo cuando fallan.

Cada contenedor guarda como mucho 50 MB de logs (5 ficheros de 10 MB) con el controlador `json-file` de Docker. Para conservarlos más tiempo o consultarlos en la plataforma de la organización, cambia el controlador en un fichero de Compose propio que se añada con `-f`, por ejemplo:

```yaml
x-logs: &logs
  driver: journald
services:
  web: { logging: *logs }
  worker: { logging: *logs }
  # … y el resto de servicios
```

La dirección IP que anota el proxy es un dato personal: la retención de los logs debe estar en el registro de actividades de tratamiento.

### Supervisión con Grafana y Loki

El perfil `supervision` añade lo necesario para consultar los logs y las métricas y recibir las alertas sin otra plataforma:

| Servicio | Qué hace |
|---|---|
| `alloy` | Recoge los logs de los contenedores de la instalación y los envía a Loki con las etiquetas `servicio` y `nivel` |
| `socket-docker` | Da a Alloy acceso a Docker solo para leer los contenedores, sus logs y las redes. El socket de Docker sin filtrar da control total del servidor |
| `loki` | Guarda los logs `RETENCION_LOGS` (30 días por defecto) y borra los más antiguos |
| `prometheus` | Lee `/metricas/` con `TOKEN_SUPERVISION`, guarda las métricas `RETENCION_METRICAS` y evalúa las reglas de [alertas.yml](alertas.yml) |
| `alertmanager` | Envía las alertas por correo a `ALERTAS_CORREO` desde `ALERTAS_REMITENTE`, con el servidor de correo de la aplicación (`SMTP_*`). Sin `ALERTAS_CORREO`, solo se ven en Grafana |
| `grafana` | Consulta de logs, métricas y alertas en `https://<servidor>/supervision/`, a través del proxy TLS |

Ninguno se publica fuera salvo Grafana, a través del proxy, y Loki, Prometheus y Alertmanager están en una red sin salida.

1. Pon `FORMATO_LOGS=json` en `.env`, para que cada registro llegue entero y con su contexto.
2. Pon en `URL_SUPERVISION` la dirección de Grafana, por ejemplo `https://anonimizador.ejemplo.es/supervision/`.
3. Si quieres las alertas por correo, configura `SMTP_*`, `ALERTAS_CORREO` y `ALERTAS_REMITENTE`.
4. Arranca con los dos perfiles: `docker compose -f compose.yaml --profile proxy --profile supervision up --detach --wait`.

En Grafana se entra con el directorio de la aplicación, con las mismas variables `LDAP_*`: los grupos de `LDAP_GRUPOS_ADMINISTRADOR` administran Grafana y los de `LDAP_GRUPOS_AUDITOR` solo consultan. Nadie más puede entrar y no hay cuenta local. Con `LDAP_GRUPOS_ANIDADOS=1` se usa la regla de Active Directory para los grupos anidados; con otro directorio, solo cuentan los miembros directos.

**Con el proveedor OpenID Connect.** Si la aplicación entra con OpenID Connect, Grafana puede usar el mismo proveedor en lugar del directorio:

1. registra en el proveedor un cliente confidencial para Grafana, con la dirección de vuelta `https://<servidor>/supervision/login/generic_oauth` y la de salida `https://<servidor>/supervision/login`. El Keycloak incluido ya lo tiene: `grafana`, con el secreto `GRAFANA_OIDC_SECRETO`;
2. pon en `.env` `GRAFANA_OIDC_CLIENTE` y `GRAFANA_OIDC_SECRETO`.

Usa `OIDC_EMISOR` y las reclamaciones de la aplicación (`OIDC_RECLAMACION_*`). Los grupos de `OIDC_GRUPOS_ADMINISTRADOR` administran Grafana y los de `OIDC_GRUPOS_AUDITOR` solo consultan, con los valores exactamente como llegan en la reclamación (aquí se distinguen mayúsculas y minúsculas). Nadie más puede entrar. Grafana lleva directamente al proveedor, y al salir cierra también allí la sesión. Las cuentas que ya había creado el directorio se enlazan por el correo; el papel se recalcula en cada entrada con los grupos, así que un correo no da más permisos que los de la propia cuenta. Si la organización usa su propia autoridad, Grafana confía en `CERTIFICADO_CA`. Si el proveedor no responde al arrancar, Grafana no arranca y lo vuelve a intentar.

Grafana no puede pedir el segundo factor como la aplicación. En el Keycloak incluido, para exigirlo también aquí, pon `segundo-factor` en «Clients → grafana → Advanced → Minimum ACR value».

En «Explore», con la fuente Loki:

- `{servicio="worker", nivel=~"WARNING|ERROR"}`: avisos y errores del worker;
- `{servicio=~"web|worker"} |= "ALERTA"`: borrados que han fallado;
- `{servicio=~"web|worker|validador"} | json | peticion="…"`: todo lo que hizo una petición, con el identificador del final de su línea en el proxy;
- `{servicio="web"} |= "auditoria.registro"`: operaciones rechazadas.

El panel «Anonimizador» (carpeta Anonimizador) reúne el estado de los servicios, los documentos terminados y fallidos por motivo, las peticiones al modelo, las colas, los avisos y errores por servicio, las operaciones rechazadas de la auditoría y las últimas líneas de aviso o error. No se puede cambiar desde Grafana: para adaptarlo, guarda una copia con otro nombre.

Además de las reglas de las métricas («Alertas»), Loki evalúa las de los logs ([reglas-loki/alertas.yml](../docker/supervision/reglas-loki/alertas.yml)) y avisa de:

- una línea `ALERTA` (un borrado que ha fallado);
- errores en los logs de un servicio;
- un fichero rechazado por el antivirus;
- más de 20 entradas rechazadas o más de 20 accesos denegados en 10 minutos;
- el directorio no disponible al entrar;
- un proceso del worker o del validador terminado a la fuerza, normalmente por falta de memoria.

Las alertas de las dos fuentes se ven en Grafana («Alerting», con la fuente Alertmanager) y llegan por correo si está configurado.

Con Podman, indica su socket en `SOCKET_DOCKER`, por ejemplo `/run/user/1000/podman/podman.sock`.

**Con la plataforma de la organización.** Si ya hay un Loki, arranca solo `socket-docker` y `alloy`, y pon en `LOKI_URL` su dirección de envío (`https://loki.ejemplo.es/loki/api/v1/push`): `docker compose -f compose.yaml --profile supervision up --detach socket-docker alloy`. Si necesita autenticación, monta tu propia versión de `docker/supervision/config.alloy`. Si hay un Prometheus, añade la aplicación como en «Métricas».

## Capacidad

### Objetivos

Con la carga prevista (varios cientos de personas registradas, pocas a la vez y lotes de hasta 100 documentos):

- **Aceptar un lote** de 100 documentos en menos de 5 s, sin contar lo que tarde en llegar por la red. Solo se comprueban el tamaño y el formato; el antivirus y el análisis se hacen después (`anonimizador_validacion_segundos`).
- **Empezar** un documento en menos de un minuto si hay tareas libres (`anonimizador_cola_espera_segundos`).
- **Procesar** un documento de 2 páginas de texto en menos de un minuto con un modelo sin razonamiento (`anonimizador_fase_segundos{fase="total"}`).
- **Memoria** del proceso web estable al aceptar lotes: los ficheros se guardan de uno en uno.

### Qué ajustar

| Dónde | Qué | Cuándo cambiarlo |
| --- | --- | --- |
| `TAREAS_SIMULTANEAS` | Documentos que procesa a la vez el worker (2) | Si hay CPU y memoria libres. Si casi todo el tiempo se va en esperar al modelo (`anonimizador_fase_segundos{fase="modelo"}`), puede ser mayor que el número de núcleos |
| `VALIDACIONES_SIMULTANEAS` | Ficheros que comprueba a la vez el validador (2) | Si `anonimizador_cola_mensajes{cola="entrada"}` crece. El worker también comprueba ficheros cuando le quedan tareas libres |
| «Configuración → Modelo de lenguaje → Peticiones simultáneas en toda la instalación» | Límite de peticiones a LiteLLM, sumando todos los documentos (0: sin límite) | Ponlo según lo que admita LiteLLM antes de aumentar `TAREAS_SIMULTANEAS`, y siempre que aparezcan respuestas `limitada`. Los documentos esperan su turno (`anonimizador_modelo_turno_segundos`) en vez de fallar. Como el resto de la configuración del modelo, vale para los trabajos que se envíen después de cambiarlo |
| «Configuración → Proceso → Documentos de lote de cada persona en la cola a la vez» | Reparto de la cola entre las personas (2) | Súbelo si suele haber tareas libres |
| `GUNICORN_CMD_ARGS` | Procesos e hilos de la aplicación web (3 × 8, en `gunicorn.conf.py`) | Con muchas personas a la vez: `--workers=5 --threads=16`. Cada hilo puede tener una conexión a PostgreSQL abierta |
| `CONEXION_BD_SEGUNDOS` | Tiempo que cada proceso conserva su conexión a PostgreSQL (60) | 0 si se usa un agrupador de conexiones externo (PgBouncer en modo transacción) |

Los ficheros subidos se guardan, mientras dura la petición, en el volumen `subidas`, en disco: deja espacio para los lotes que puedan llegar a la vez (100 × 50 MB cada uno, como mucho).

### Prueba de carga

La prueba de carga (ver [evaluacion/carga/README.md](../evaluacion/carga/README.md)) envía a la vez lotes completos por la API y espera a que terminen. Mide:

- el tiempo que se tarda en aceptar un lote;
- el ritmo de proceso;
- los errores.

El modelo está simulado, con una latencia fija por petición: los tiempos reales dependen sobre todo del modelo.

Resultados del 15 de diciembre de 2026, antes de aceptar los lotes sin esperar a la comprobación, con la instalación de servidor completa (proxy TLS incluido) en un equipo de 16 núcleos y 32 GB:

- documentos de 2 páginas de texto, con nombres, DNI, teléfonos y correos;
- modelo simulado con 1,5 s por petición;
- sin antivirus.

| Tareas en paralelo (`TAREAS_SIMULTANEAS`) | Carga | Documentos terminados | Fallos | Duración | Ritmo | Aceptar un lote |
| --- | --- | --- | --- | --- | --- | --- |
| 2 (por defecto) | 5 personas a la vez, un lote de 100 cada una | 500 | 0 | 21,9 min | 22,8 documentos/min (45,7 páginas/min) | Hasta 51 s |
| 4 | 3 personas a la vez, un lote de 100 cada una | 300 | 0 | 7,4 min | 40,3 documentos/min (80,7 páginas/min) | Hasta 24 s |

El worker usó menos de 400 MB y la aplicación web unos 300 MB. Con estas cifras, la carga prevista (varios cientos de personas registradas, pocas a la vez y lotes de hasta 100 documentos) cabe con holgura en un servidor de 4 núcleos y 8 GB con 2 o 4 tareas en paralelo. Una persona sola tiene como mucho 2 documentos en proceso, o los que indique «Configuración → Proceso». Con el ritmo medido en la prueba corta (unos 14 documentos por minuto con 2 en paralelo), su lote de 100 tarda unos 7 minutos. Si suele haber tareas libres, sube ese valor.

Con un modelo real, cada documento tarda además lo que el modelo tarde en responder sus fragmentos, de 3000 caracteres por defecto y 4 en paralelo. Los documentos escaneados tardan bastante más, porque cada página se lee con OCR. Repite la prueba con tu modelo y con documentos parecidos a los reales antes de la puesta en servicio.

Para dimensionar:

- **Tareas en paralelo.** Cada tarea procesa un documento y necesita hasta `memoria` MB (configuración «Proceso», 1024 por defecto) más unos 300 MB. Aumenta `TAREAS_SIMULTANEAS` si hay memoria y CPU libres. El ritmo crece casi en proporción hasta llegar al número de núcleos o al límite de peticiones simultáneas del modelo.
- **Reparto justo.** Los lotes se reparten entre las personas: cada una tiene como mucho 2 documentos en la cola, o los que indique «Configuración → Proceso». Un lote grande no bloquea a las demás.
- **Lo que más tarda** es la lectura OCR de las páginas escaneadas y la del resultado al verificarlo, que dependen de la CPU. Le siguen las peticiones al modelo, que dependen del servidor LiteLLM.
- **Antivirus.** Si se usa, añade unos 3 GB de memoria y algo de tiempo en cada subida.

## Variables de entorno

Referencia de todas las variables de `.env`, en el mismo orden que [.env.example](../.env.example). Los secretos se pueden dar en ficheros en lugar de aquí: ver «Secretos en ficheros». Se leen al arrancar cada contenedor: un cambio se aplica con `docker compose -f compose.yaml --profile proxy up --detach`, que vuelve a crear solo los contenedores afectados. Una variable vacía equivale a no ponerla. Lo que se cambia sin reiniciar está en «Configuración», dentro de la aplicación (ver [manual-administracion.md](manual-administracion.md)).

### Obligatorias

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `CLAVE_SECRETA` | | Firma las sesiones y los formularios. `openssl rand -base64 48` |
| `CLAVES_CIFRADO` | | Cifran los contenidos. La primera cifra; las demás, separadas por comas, solo descifran lo anterior a una renovación. `openssl rand -hex 32` |
| `POSTGRES_PASSWORD` | | Cuenta propietaria de la base de datos: solo la usan `migrar` y `caducar_auditoria`. `openssl rand -hex 24` |
| `POSTGRES_CLAVE_APP` | | Cuenta de la aplicación, que no puede modificar la auditoría. Distinta de la anterior |
| `HOSTS_PERMITIDOS` | | Nombres con los que se accede, separados por comas |
| `URL_PUBLICA` | | Dirección completa (`https://…`). Sin ella, los avisos por correo no enlazan al trabajo |
| `LDAP_SERVIDOR`, `LDAP_STARTTLS`, `LDAP_CERTIFICADO_CA` | | Directorio y su cifrado: ver el README |
| `LDAP_USUARIO`, `LDAP_CLAVE` | | Cuenta de solo lectura para buscar usuarios y grupos |
| `LDAP_BASE_USUARIOS`, `LDAP_BASE_GRUPOS` | | Dónde se buscan |
| `LDAP_GRUPOS_USUARIO`, `LDAP_GRUPOS_ADMINISTRADOR`, `LDAP_GRUPOS_AUDITOR`, `LDAP_GRUPOS_CORRESPONDENCIAS` | | Grupos que dan cada rol, separados por punto y coma |
| `LDAP_ATRIBUTO_USUARIO`, `LDAP_FILTRO_USUARIOS`, `LDAP_FILTRO_GRUPOS`, `LDAP_GRUPOS_ANIDADOS`, `LDAP_ATRIBUTO_NOMBRE`, `LDAP_ATRIBUTO_APELLIDOS`, `LDAP_ATRIBUTO_CORREO` | OpenLDAP | Esquema del directorio. En Active Directory, `LDAP_ATRIBUTO_USUARIO=sAMAccountName` |
| `OIDC_EMISOR`, `OIDC_CLIENTE`, `OIDC_SECRETO` | | Acceso con OpenID Connect, en lugar del directorio o junto a él (hace falta uno de los dos): ver «Acceso con OpenID Connect» |
| `OIDC_AMBITOS`, `OIDC_RECLAMACION_USUARIO`, `OIDC_RECLAMACION_GRUPOS` | `preferred_username`, `groups` | Ámbitos adicionales y reclamaciones con el nombre de la cuenta y sus grupos |
| `OIDC_GRUPOS_USUARIO`, `OIDC_GRUPOS_ADMINISTRADOR`, `OIDC_GRUPOS_AUDITOR`, `OIDC_GRUPOS_CORRESPONDENCIAS` | | Valores de la reclamación de grupos que dan cada rol, separados por punto y coma |
| `OIDC_ACR_SEGUNDO_FACTOR` | | Valor de `acr` que indica segundo factor, para exigirlo en «Configuración → Seguridad». Con el Keycloak incluido, `segundo-factor` |
| `LDAP_ACCESO` | 1 | Con 0, la aplicación no usa el directorio para entrar: solo lo usan Keycloak y Grafana |
| `LITELLM_BASE_URL`, `LITELLM_API_KEY` | | Servidor LiteLLM, con la ruta de la API (`…/v1`), y su clave |

### Proxy TLS

Ver «Proxy TLS».

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `CERTIFICADOS` | `./certificados` | Carpeta con `servidor.crt` y `servidor.key` |
| `PUERTO_HTTPS`, `PUERTO_HTTP` | 443, 80 | Puertos del servidor |
| `PETICION_MAXIMA` | `5g` | Tamaño máximo de una petición: como mínimo, documentos por lote × tamaño máximo de cada fichero («Configuración → Documentos»). Si se suben esos límites sin subir este, los lotes grandes se rechazan con el error 413; «Entorno del servidor» lo avisa. Con un proxy propio, pon aquí lo que admita |
| `PROXIES` | 1 | Proxies delante de la aplicación, incluido el del perfil `proxy`. Cada uno debe añadir `X-Forwarded-For` |
| `PUERTO` | 8000 | Puerto de la aplicación en `127.0.0.1`, para la supervisión o un proxy propio |

### Servicios opcionales

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `SMTP_SERVIDOR`, `SMTP_PUERTO`, `SMTP_CIFRADO`, `SMTP_USUARIO`, `SMTP_CLAVE` | | Correo de los avisos (`starttls`, `ssl` o vacío). Se activan en «Configuración → Avisos por correo» |
| `CLAMAV` | | `servidor:puerto` de clamd (`clamav:3310` con el perfil `antivirus`). Si no responde, no se aceptan ficheros |
| `ALMACEN_S3_URL`, `ALMACEN_S3_BUCKET`, `ALMACEN_S3_CLAVE`, `ALMACEN_S3_SECRETO`, `ALMACEN_S3_REGION` | `anonimizador`, `us-east-1` | Almacenamiento de objetos: ver «Almacenamiento de objetos» |
| `RUSTFS_RAIZ_CLAVE`, `RUSTFS_RAIZ_SECRETO` | Las de la aplicación | Cuenta raíz del RustFS del compose. Con ellas, la aplicación tiene su propia cuenta, limitada a su bucket |
| `TOKEN_SUPERVISION` | | Token de `/salud/servicios/` y `/metricas/`. Sin él, no responden. `openssl rand -hex 32` |
| `URL_SUPERVISION` | `https://localhost/supervision/` | Perfil `supervision`: dirección de Grafana, para sus enlaces |
| `KEYCLOAK_BD_CLAVE` | | Perfil `identidad`: cuenta de Keycloak en PostgreSQL. `migrar` crea la cuenta y su base de datos. `openssl rand -hex 24` |
| `IDENTIDAD_ADMIN`, `IDENTIDAD_ADMIN_CLAVE` | `admin` | Perfil `identidad`: administrador temporal de la primera vez |
| `IDENTIDAD_DIRECTORIO`, `IDENTIDAD_FILTRO_USUARIOS` | `ad` | Perfil `identidad`: tipo de directorio (`ad` u `openldap`) y filtro LDAP adicional para las cuentas, sin el nombre: `(memberOf=cn=…)` |
| `IDENTIDAD_TITULO` | `Anonimizador` | Perfil `identidad`: título de las páginas de acceso de Keycloak |
| `URL_IDENTIDAD` | `URL_PUBLICA` + `/identidad` | Perfil `identidad`: dirección pública de Keycloak |
| `RED_ADMINISTRACION_IDENTIDAD` | `all` | Perfil `identidad`: red desde la que se puede administrar Keycloak, como `10.1.2.0/24` |
| `GRAFANA_OIDC_CLIENTE`, `GRAFANA_OIDC_SECRETO` | | Perfil `supervision`: cliente de Grafana en el proveedor OpenID Connect (en el Keycloak incluido, `grafana`) y su secreto. Con ellos, se entra en Grafana con el proveedor en lugar del directorio |
| `RETENCION_LOGS`, `RETENCION_METRICAS` | `30d` | Perfil `supervision`: cuánto se guardan los logs en Loki y las métricas en Prometheus |
| `ALERTAS_CORREO`, `ALERTAS_REMITENTE` | | Perfil `supervision`: destinatarios de las alertas, separados por comas, y remitente. Usan `SMTP_*` |
| `LOKI_URL` | `http://loki:3100/loki/api/v1/push` | Perfil `supervision`: a qué Loki envía Alloy los logs |
| `SOCKET_DOCKER` | `/var/run/docker.sock` | Perfil `supervision`: socket de Docker o Podman del que se leen los logs |

### Red corporativa

Ver «Red corporativa».

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY` | | Proxy de salida hacia LiteLLM y destinos que no pasan por él |
| `CERTIFICADO_CA` | | Autoridad de la organización (PEM) para LiteLLM, el proxy de salida o el almacenamiento de objetos |

### Capacidad

Ver «Capacidad».

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `TAREAS_SIMULTANEAS` | 2 | Documentos que procesa a la vez el worker |
| `VALIDACIONES_SIMULTANEAS` | 2 | Ficheros que comprueba a la vez el validador |
| `GUNICORN_CMD_ARGS` | 3 procesos × 8 hilos | Procesos e hilos de la aplicación web, por ejemplo `--workers=5 --threads=16` (ver `gunicorn.conf.py`) |
| `CONEXION_BD_SEGUNDOS` | 60 | Tiempo que cada proceso conserva su conexión a PostgreSQL. 0 con un agrupador de conexiones externo |

### Diagnóstico y emergencia

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `NIVEL_LOGS` | `INFO` | `DEBUG`, `INFO`, `WARNING` o `ERROR`. `DEBUG` incluye nombres de usuario y DN: solo para diagnosticar |
| `FORMATO_LOGS` | `texto` | `texto` o `json`: ver «Logs» |
| `ACCESO_LOCAL` | | `1` permite la cuenta de emergencia (ver el README). Vacíala al terminar |

### Solo desarrollo

| Variable | Por defecto | Para qué |
| --- | --- | --- |
| `PUERTO_POSTGRES`, `PUERTO_REDIS`, `PUERTO_LDAP`, `PUERTO_LDAPS`, `PUERTO_RUSTFS`, `PUERTO_GRAFANA`, `PUERTO_KEYCLOAK` | 5432, 6379, 1389, 1636, 9000, 3000, 8080 | Puertos del equipo para los servicios de `compose.override.yaml` |

La integración continua comprueba que cada variable que lee la aplicación llega a sus contenedores y que este apartado y `.env.example` las recogen todas. Quien administra la aplicación ve en «Configuración → Entorno del servidor» qué servicios están configurados, sin secretos, y los avisos de combinaciones que no funcionan.
