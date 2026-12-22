# Manual de administración

Para las personas con los roles de administración y auditoría. La instalación, la actualización, las copias y la supervisión del servidor están en [despliegue.md](despliegue.md).

## Roles y acceso

Los roles se asignan con grupos del directorio (variables `LDAP_GRUPOS_*`, ver el README):

| Rol | Puede |
| --- | --- |
| Usuario | Procesar textos, documentos y lotes y ver sus propios trabajos |
| Correspondencias | Además, descargar las tablas de correspondencias de sus trabajos |
| Administración | Configurar la aplicación y ver el cuadro de mando |
| Auditoría | Consultar y exportar la auditoría, el informe de consumo y el cuadro de mando |

Los roles no se incluyen unos a otros. La administración no ve los trabajos de nadie ni la auditoría. La auditoría no puede cambiar la configuración.

- Para dar de alta a alguien, añádelo al grupo del directorio. Su cuenta se crea la primera vez que entra.
- Para darlo de baja, quítalo del grupo. Ya no podrá volver a entrar, y en unos minutos dejan de funcionar sus tokens de la API. Si hay que cortar ya una sesión abierta, reduce temporalmente la duración de las sesiones o reinicia la aplicación.
- Si se entra con el proveedor de identidad de la organización (OpenID Connect), la aplicación no puede consultar el directorio fuera de la entrada. Para cortar ya las sesiones de alguien, ciérralas en el proveedor: avisa a la aplicación y terminan en la siguiente petición. Sus tokens de la API funcionan mientras entre en la aplicación al menos una vez cada 30 días («Configuración → API»); al quitarlo del grupo, dejan de funcionar en cuanto vuelve a intentar entrar o, como tarde, pasado ese plazo.

Con el proveedor de identidad (OpenID Connect) se puede exigir un segundo factor a todas las cuentas o solo a administración y auditoría («Configuración → Seguridad»). La primera vez, el proveedor pide dar de alta una aplicación de autenticación en el móvil. Si alguien la pierde, hay que borrar su segundo factor en el proveedor (en el Keycloak incluido: «Users → la cuenta → Credentials») para que lo vuelva a dar de alta.

Si el directorio falla, la cuenta de emergencia permite entrar (ver el README). Su uso queda en la auditoría.

## Configuración

Las páginas de la administración están en «Administración», en el menú principal: «Configuración», «Auditoría» y «Cuadro de mando», según el rol. En «Configuración» hay una sección para cada grupo de parámetros. Los cambios se aplican a los trabajos que se envíen a partir de ese momento: un trabajo enviado conserva la configuración que tenía. Cada cambio queda en la auditoría, con quién lo hizo y qué parámetros cambió. Algunas secciones tienen un botón para probar el servicio que usan, sin mostrar direcciones ni claves; cada prueba también queda en la auditoría.

| Sección | Qué se decide |
| --- | --- |
| Modelo de lenguaje | El modelo de detección y, si lo hay, el modelo con visión, elegidos de la lista que ofrece LiteLLM. Parámetros adicionales de cada uno, en JSON, por ejemplo para quitar el razonamiento (ver «Elección del modelo» en `despliegue.md`). Tiempo de espera, reintentos, peticiones simultáneas por documento y en toda la instalación (ver «Capacidad» en `despliegue.md`), y tamaño de los fragmentos. «Comprobar la conexión» avisa si el modelo razona y propone cómo quitarlo |
| Lectura de escaneados | Si se usa el modelo con visión para leer las páginas escaneadas. El modelo con visión también reconoce firmas manuscritas, logos y sellos en las imágenes, si quien envía el trabajo lo pide: una petición por cada imagen distinta y otra por cada página escaneada (hasta 50), que cuentan en el consumo. Sin él, «Anonimizar los logos» y «Anonimizar los sellos» no se pueden elegir |
| Documentos | Tamaño, páginas y caracteres máximos, y documentos por lote. «Probar el antivirus» comprueba que responde y que detecta el fichero de prueba estándar (EICAR). Si se suben los límites, quien administra el servidor debe subir también `PETICION_MAXIMA` (ver `despliegue.md`) |
| Proceso | Confianza mínima de las reglas, memoria y tiempo máximos para leer cada documento, documentos de lote de cada persona en la cola a la vez, si el modo seguro es opcional u obligatorio, qué se hace si la verificación vuelve a encontrar datos detectados (entregar el resultado con un aviso y la lista de esos datos, la opción por defecto, o no entregarlo), y si la revisión de lo detectado está desactivada, es opcional o es obligatoria |
| Retención | Cuánto se conservan los resultados, los trabajos sin enviar, los pendientes de revisión, las tablas de correspondencias y la auditoría. «Probar el almacenamiento» comprueba el almacenamiento de objetos, si se usa: que no conserva lo borrado y que se puede guardar, leer y borrar |
| Tipos de dato predefinidos | Los que no se ofrecen a nadie |
| Seguridad | Intentos de acceso fallidos por persona y por dirección, espera tras superarlos, inactividad y duración máxima de la sesión, y a quién se exige el segundo factor (con el proveedor de identidad) |
| Avisos por correo | Si se avisa por correo al terminar un trabajo |
| Límites de uso | Documentos, páginas y tokens del modelo al día y al mes, por persona y en total, y si se avisa o se impide procesar |
| API | Si está activada, la validez máxima de los tokens y cada cuántos días deben entrar las cuentas del proveedor de identidad para que sus tokens sigan funcionando |
| Apariencia | Nombre de la aplicación y de la organización, colores (también los del modo oscuro opcional, que sigue la preferencia del equipo), tipos de letra, unidad responsable, canal de soporte (aparece en el pie y en la página «Ayuda») y aviso de la página de acceso. Los colores deben cumplir los contrastes de WCAG 2.1 AA: ver [apariencia.md](apariencia.md) |

### Entorno del servidor

«Configuración → Entorno del servidor» muestra lo que se configura en el servidor, fuera de la aplicación (ver «Variables de entorno» en [despliegue.md](despliegue.md)), sin direcciones, cuentas ni claves:

- **Servicios:** si están configurados el directorio, LiteLLM, el correo, el antivirus, el almacenamiento de objetos, la dirección pública, la supervisión, el proxy de salida y la autoridad de certificación de la organización, y si la conexión va cifrada. Cada servicio que se puede probar enlaza a su sección.
- **Avisos:** combinaciones que no funcionan o que conviene revisar. Por ejemplo, avisos por correo sin servidor de correo o sin dirección pública, lotes que no caben en el proxy con los límites de «Documentos», el directorio sin cifrar, la cuenta de emergencia permitida o los logs en nivel DEBUG.
- **Capacidad:** los valores que puede ver la aplicación web.

Para cambiar algo, avisa a quien administra el servidor.

### Catálogos comunes

Lo que se crea en «Configuración» está disponible para todas las personas:

- **Tipos de dato:** por ejemplo, números de expediente o referencias propias de la organización. Hay plantillas para los habituales en la Administración. Se pueden probar con un texto de ejemplo antes de guardarlos.
- **Listas de excepciones:** términos que no se ocultan nunca, como los nombres de los organismos o los cargos públicos. Se pueden importar desde un fichero de texto o CSV.
- **Perfiles:** configuraciones habituales, como «Resoluciones para publicar».
- **Logos permitidos:** los logos que no se ocultan aunque se elija «Anonimizar los logos», como el de la propia organización. Sube cada versión que uses, recortada al logo, en PNG, JPEG o WebP. Solo se guardan una miniatura y una huella de su aspecto: se reconoce aunque cambie de tamaño o de calidad, no si cambia de color o de forma.

Cada persona puede además tener los suyos en «Mis ajustes».

### Decisiones recomendadas antes de empezar

- **Modelo.** Usa un modelo que se ejecute en infraestructura propia, o con un contrato de encargo del tratamiento que impida conservar los textos. Ver [ens-proteccion-datos.md](ens-proteccion-datos.md).
- **Modo seguro.** Hazlo obligatorio si los documentos van a publicarse y no importa perder la accesibilidad del PDF.
- **Revisión.** Hazla obligatoria si cada resultado debe pasar por una persona antes de usarse. Mientras espera, el original se conserva cifrado: el plazo de los pendientes de revisión es también el de ese original.
- **Retención.** Usa los plazos más cortos que permita el trabajo de las unidades.
- **Límites.** Empieza en modo aviso para conocer el uso real, y pasa a bloqueo si hace falta.
- **Antivirus.** Actívalo si los documentos llegan de fuera de la organización.

## Cuadro de mando

«Cuadro de mando» muestra, para un periodo y un grupo:

- **Uso:** trabajos, documentos, páginas y personas activas, con su desglose por procedimiento, forma de ocultar, tipo de trabajo y tipo de dato.
- **Errores y tiempos:** documentos fallidos por motivo y tiempos de proceso.
- **Estado actual:** la cola y los límites que llevan consumido el 80 % o más.

Solo contiene cifras. Coincide con el informe de consumo: los dos cuentan lo que ha terminado correctamente.

Qué mirar:

- **Muchos fallos de verificación (`verificacion_fallo`).** Solo si la verificación está configurada para no entregar. Algún tipo de documento deja restos que la limpieza no elimina. Recomienda el modo seguro para esos documentos o hazlo obligatorio, y comunica el caso a quien mantenga la aplicación.
- **Fallos del modelo (`modelo_*`).** Revisa el servidor LiteLLM.
- **Tiempos que crecen o una cola larga.** Falta capacidad: ver «Capacidad» en [despliegue.md](despliegue.md).

## Auditoría

«Auditoría» permite buscar por fechas, persona, operación y resultado, y exportar a CSV. Registra:

- las entradas y las salidas, incluidos los intentos fallidos;
- los accesos denegados;
- cada trabajo, descarga, borrado y cambio de configuración;
- las operaciones hechas con la API, con el identificador del token.

Nunca contiene textos, datos detectados ni nombres de fichero. La consulta y la exportación también se registran.

El «Informe de consumo» da el uso por persona en un periodo.

La aplicación no puede modificar ni borrar la auditoría. Los registros más antiguos que el plazo de retención se eliminan con una orden que usa la cuenta propietaria de la base de datos. Prográmala, por ejemplo una vez al mes:

```sh
docker compose -f compose.yaml run --rm migrar python manage.py caducar_auditoria
```

## Incidencias habituales

| Síntoma | Causa probable | Qué hacer |
| --- | --- | --- |
| Nadie puede entrar | El directorio no responde o ha cambiado su certificado | Revisa el log del servicio `web` y las variables `LDAP_*`. Si es urgente, usa la cuenta de emergencia |
| Los trabajos se quedan en espera | Las tareas están paradas | `/salud/servicios/` indicará `tareas: false`: revisa los servicios `worker` y `planificador` |
| Todos los documentos fallan con «modelo» | LiteLLM no responde o el modelo ha cambiado de nombre | Revisa LiteLLM y «Configuración → Modelo de lenguaje» |
| Cada documento tarda minutos | El modelo de detección razona | «Comprobar la conexión» en «Configuración → Modelo de lenguaje» propone los parámetros adicionales que lo quitan, o elige otro modelo |
| No se acepta ningún fichero | El antivirus está configurado y no responde | «Probar el antivirus» en «Configuración → Documentos» lo confirma. Revisa el servicio `clamav`, que tarda varios minutos en arrancar |
| Una persona no ve una opción | Le falta el rol | Añádela al grupo del directorio. El cambio se aplica la próxima vez que entre |
| Aparece «ALERTA» en el log | No se ha podido borrar algo caducado | Se reintenta solo. Si se repite, revisa la base de datos y, si se usa, el almacenamiento de objetos |
| «Servicio no disponible» al subir o descargar | El almacenamiento de objetos no responde | «Probar el almacenamiento» en «Configuración → Retención» lo confirma, igual que `almacen: false` en `/salud/servicios/`. Revisa el servicio `rustfs` o el almacenamiento de la organización. Los documentos en proceso se reintentan solos |
