# ENS y protección de datos

Propuesta para que la revisen el responsable de seguridad y el delegado de protección de datos (DPD). **No sustituye a la categorización, al análisis de riesgos ni a la evaluación de impacto (EIPD)**, que corresponde hacer y aprobar a la organización.

Aplica el Real Decreto 311/2022 (ENS), el Reglamento (UE) 2016/679 (RGPD) y la Ley Orgánica 3/2018.

## Decisiones que se piden

1. Categoría del sistema. Se propone **MEDIA**.
2. Si el tratamiento necesita una EIPD. Se propone **hacerla**.
3. Si se admite LDAP sin cifrar. Se recomienda **no admitirlo en producción**.
4. Si basta con usuario y contraseña o se exige un segundo factor.
5. Plazos de conservación. Los valores por defecto están en la tabla de [datos](#datos-que-se-conservan).
6. Quién comprueba y con qué frecuencia que LiteLLM [no guarda los textos](#litellm).

## Qué hace el sistema

Los empleados envían textos o documentos. La aplicación localiza los datos personales con reglas y con un modelo de lenguaje privado, y devuelve una copia con esos datos eliminados o sustituidos.

Los documentos pueden contener **cualquier dato personal**, incluidas las categorías especiales del artículo 9 del RGPD, como la salud, y datos de personas sin relación con la aplicación.

El resultado reduce el riesgo, pero **no garantiza la anonimización**:

- La detección puede omitir datos. La verificación solo garantiza que no quedan los datos *detectados*. Con la configuración por defecto, si encuentra alguno, el resultado se entrega igualmente con un aviso y la lista de esos datos, y quien lo recibe decide si le basta; se puede configurar para que no se entregue.
- Aunque no queden identificadores, alguien puede ser reconocible por el contexto.
- Un resultado pseudonimizado sigue siendo un dato personal (artículo 4.5 y considerando 26 del RGPD).

Por eso una persona debe revisar cada resultado antes de difundirlo.

## Flujo de datos

```mermaid
flowchart LR
    U[Navegador] -->|HTTPS| P[Proxy de la organización]
    P -->|HTTP, red local| W[Web]
    W -->|LDAPS o StartTLS| L[Directorio LDAP]
    W -->|contenido cifrado| B[(PostgreSQL)]
    W -->|solo identificadores| R[(Redis)]
    R --> T[Worker]
    T -->|contenido cifrado| B
    W -.->|contenido cifrado, opcional| O[(Almacenamiento de objetos)]
    T -.-> O
    T -->|texto y, opcionalmente, imágenes| M[LiteLLM]
    M --> S[Modelo privado]
    T -->|avisos sin datos| C[Correo]
```

Las líneas hacia LiteLLM son las únicas por las que salen de la aplicación textos sin anonimizar. Si se configura un almacenamiento de objetos compatible con S3 (`ALMACEN_S3_URL`), el contenido de los documentos se guarda allí en lugar de en PostgreSQL, cifrado por la aplicación antes de enviarlo.

### Datos que se conservan

| Dato | Dónde | Protección | Plazo por defecto | Issue |
| --- | --- | --- | --- | --- |
| Original | PostgreSQL o almacenamiento de objetos | Cifrado | Hasta terminar el proceso | #12, #22, #36 |
| Nombre del fichero | PostgreSQL o almacenamiento de objetos | Cifrado | Como el resultado | #22, #36 |
| Fichero mientras se sube | `/tmp` del contenedor, en memoria (tmpfs) | Sin cifrar, solo durante la petición | Segundos | #22 |
| Detecciones | PostgreSQL o almacenamiento de objetos | Cifrado | Hasta terminar el proceso | #12, #36 |
| Resultado | PostgreSQL o almacenamiento de objetos | Cifrado | 24 horas | #12, #36 |
| Tabla de correspondencias | PostgreSQL | Cifrado y permiso específico | 30 días | #17, #36 |
| Cuenta: nombre, usuario, correo y roles | PostgreSQL | Acceso restringido | Mientras exista la cuenta | #6, #36 |
| Auditoría: usuario, IP y operación | PostgreSQL | Solo inserción | 2 años | #8 |
| Intentos de acceso | Redis | Resumen criptográfico | 15 minutos | #6 |

### LiteLLM

LiteLLM es un servicio independiente de esta aplicación y no se ha podido comprobar su configuración. Quien lo administre debe confirmar que:

- [ ] No guarda mensajes ni respuestas en su base de datos (`store_prompts_in_spend_logs` desactivado).
- [ ] No los envía a herramientas de observación, o tiene `turn_off_message_logging: true`.
- [ ] No usa una caché de respuestas para esta clave.
- [ ] No está activo el registro detallado (`set_verbose`, `--detailed_debug`).
- [ ] El servidor del modelo tampoco registra las peticiones.
- [ ] La conexión usa HTTPS si atraviesa una red que no sea de confianza.
- [ ] La clave de la aplicación solo da acceso a los modelos que necesita.

**Cómo comprobarlo:** procesar un texto con una palabra inventada y buscarla después en la base de datos, los logs y las herramientas conectadas a LiteLLM y al servidor del modelo. Conviene repetirlo tras cada actualización.

## Propuesta de categoría

| Dimensión | Nivel | Motivo |
| --- | --- | --- |
| Confidencialidad | Medio | Trata datos personales de terceros en claro, aunque durante poco tiempo. Puede ser **alto** si se van a procesar datos de salud, menores o violencia de género de forma habitual |
| Integridad | Medio | Un resultado alterado o incompleto puede llevar a publicar datos personales |
| Trazabilidad | Medio | Hay que poder saber quién procesó y descargó cada documento |
| Autenticidad | Medio | El acceso a los documentos depende de identificar bien a cada persona |
| Disponibilidad | Bajo | Una parada retrasa el trabajo, pero no impide prestar servicios |

La categoría es la de la dimensión con mayor nivel: **MEDIA**.

## Medidas del ENS

Solo se incluyen las medidas del anexo II en las que interviene la aplicación. Las organizativas, de personal e instalaciones corresponden a la organización.

| Medida | Cómo se cubre | Issue | Estado |
| --- | --- | --- | --- |
| op.pl.2 Arquitectura de seguridad | Este documento y los `compose.yaml` | #5, #11 | Hecho |
| op.acc.1 Identificación | Cuentas personales del directorio | #6 | Hecho |
| op.acc.2 Requisitos de acceso | Permisos por rol. Todo es privado salvo el acceso, la accesibilidad y el estado | #7 | Hecho |
| op.acc.3 Segregación de funciones | Usuario, administrador y auditor son independientes | #7 | Hecho |
| op.acc.4 Gestión de derechos de acceso | Los da la pertenencia a grupos del directorio | #7 | Hecho |
| op.acc.6 Mecanismo de autenticación | Contraseña del directorio y límite de intentos, o el proveedor de identidad con OpenID Connect. Segundo factor configurable en «Configuración → Seguridad» (nadie, todas las cuentas o administración y auditoría), pedido por el proveedor y comprobado por la aplicación (`acr`); el perfil `identidad` incluye Keycloak con TOTP | #6, #110, #159, #160, #161 | Cumplido si se exige el segundo factor: con el Keycloak incluido o con el proveedor de la organización |
| op.exp.2 Configuración de seguridad | Valores seguros por defecto. No arranca sin los secretos | #5, #9 | Hecho |
| op.exp.4 Mantenimiento y actualizaciones | Dependabot y revisión semanal de vulnerabilidades | #5 | Hecho |
| op.exp.5 Gestión de cambios | Cambios por *pull request* con comprobaciones automáticas | #5 | Hecho |
| op.exp.6 Protección frente a código dañino | Solo se aceptan PDF, por su contenido y no por la extensión. Antivirus ClamAV opcional (`CLAMAV`): si está configurado y no responde, no se acepta nada. Cada PDF se lee en un proceso aparte, sin las claves y con límites de memoria y tiempo | #22 | Hecho. **A decidir:** activar el antivirus |
| op.exp.8 Registro de la actividad | Auditoría de solo inserción. Las operaciones rechazadas también quedan en los logs, que pueden conservarse en Loki (perfil `supervision`) con acceso solo para administración y auditoría | #8, #148, #150 | Hecho. **A decidir:** retención de los logs (`RETENCION_LOGS`), que incluyen direcciones IP |
| op.exp.10 Protección de claves criptográficas | AES-256-GCM. Claves fuera de la base de datos y con posibilidad de renovarlas. Las claves y demás secretos pueden guardarse como secretos de Docker, fuera de `.env` y de la configuración de los contenedores | #12, #131 | Hecho |
| op.mon.3 Vigilancia | Estado de los servicios, métricas para Prometheus, reglas de alerta y cuadro de mando ([despliegue.md](despliegue.md#supervisión)). Perfil `supervision` con Grafana, Loki, Prometheus y Alertmanager | #37, #40, #150 | Hecho |
| mp.com.2 Confidencialidad de las comunicaciones | HTTPS obligatorio, con un proxy TLS 1.2 o superior incluido. LDAP cifrado, con un aviso si no lo está | #5, #6, #37 | A decidir: LDAP sin cifrar |
| mp.com.3 Integridad y autenticidad | Se comprueban los certificados | #6 | Hecho |
| mp.com.4 Separación de flujos en la red | La base de datos y Redis están en una red sin salida | #5 | Hecho |
| mp.sw.1 Desarrollo de aplicaciones | Tests y datos de prueba sintéticos | #1, #5 | Hecho |
| mp.sw.2 Aceptación y puesta en servicio | [Revisión de seguridad y accesibilidad](revision-seguridad.md), con análisis automáticos en cada cambio | #37 | Hecho. **Pendiente:** prueba de intrusión independiente y revisión manual de la accesibilidad |
| mp.info.1 Datos personales | Este documento, la retención y el borrado automáticos, y la minimización | #11, #36 | Hecho |
| mp.info.5 Limpieza de documentos | Se eliminan metadatos y elementos ocultos, y una verificación independiente lo comprueba antes de entregar | #3, #27, #29 | Hecho |
| mp.info.6 Copias de seguridad | Scripts de copia y restauración. La restauración se prueba en cada cambio. El almacenamiento de objetos, si se usa, no se copia: solo guarda contenido de vida corta | #36, #37, #124 | Hecho. La organización programa las copias y las custodia aparte de las claves |
| mp.s.2 Protección de servicios web | Política de contenido, protección CSRF y validación de entradas | #5, #10 | Hecho |
| mp.s.4 Protección frente a denegación de servicio | Límites de tamaño, uso, memoria y tiempo de proceso; reparto justo de la cola; límite de las peticiones en el proxy | #22, #34, #37 | Hecho |

«Hecho» indica que la función existe y tiene tests. La eficacia de la medida la valora la auditoría.

## Riesgos para las personas

| Riesgo | Consecuencia | Medidas | Riesgo que queda |
| --- | --- | --- | --- |
| No se detecta un dato | Se difunde un documento con datos personales | Reglas y modelo combinados, umbral configurable, revisión del resultado y aviso de escaneados dudosos | **El principal.** Depende de la revisión humana |
| El dato se tapa, pero sigue en el fichero | Cualquiera puede recuperarlo | Eliminación real, limpieza de elementos ocultos, verificación independiente y modo seguro | Bajo |
| La persona es reconocible por el contexto | Reidentificación | Ninguna técnica: exige valoración humana | **Medio.** Hay que formar a los usuarios |
| Se cruzan resultado y correspondencias | Se revierte la pseudonimización | Cifrado, permiso específico, caducidad y auditoría de cada descarga | Bajo |
| Acceso a la base de datos o a una copia | Exposición de documentos | Cifrado con una clave externa y retención breve | Bajo, si la clave no se guarda con las copias |
| Lo borrado sigue en el almacenamiento de objetos | Se conservan documentos más de lo previsto | Borrado desde una papelera en la base de datos, limpieza de huérfanos, caducidad de 32 días en el bucket, rechazo del versionado y del bloqueo de objetos, alerta si no se borra y, con el RustFS incluido, una cuenta de la aplicación que no puede activarlos | Bajo. La organización no debe replicarlo ni copiarlo con retención |
| El modelo o LiteLLM conservan textos | Copia fuera de control | Lista de comprobación de este documento | Depende de la organización |
| Un documento contiene instrucciones para el modelo | El modelo omite datos | Las reglas no dependen del modelo. Una respuesta no válida detiene el proceso | Medio para nombres y direcciones |
| Un empleado usa la aplicación para fines ajenos | Tratamiento ilícito | Auditoría y límites de uso | Bajo |
| La auditoría permite vigilar a los empleados | Afecta a sus derechos | Solo la consulta el auditor, sin contenidos y con plazo | Bajo. Hay que informar a los usuarios |

## Apoyo a la EIPD

Se propone hacerla porque el tratamiento puede reunir varios de los criterios de la lista de la AEPD: categorías especiales de datos, personas vulnerables y uso de tecnologías nuevas.

| Apartado | Propuesta |
| --- | --- |
| Finalidad | Reducir los datos personales de un documento antes de difundirlo o reutilizarlo |
| Responsable | La organización |
| Encargados | Ninguno si LiteLLM y el modelo están en infraestructura propia. Si no, hace falta un contrato (artículo 28) |
| Base jurídica | La del tratamiento al que pertenece el documento. Debe confirmarla el DPD |
| Interesados | Las personas citadas en los documentos y los empleados que usan la aplicación |
| Decisiones automatizadas | No se toman decisiones sobre las personas |
| Transferencias internacionales | Ninguna prevista. Depende de dónde esté el modelo |
| Minimización | Cada modelo recibe solo el contenido que debe analizar. El original se borra al terminar; si se pide revisar lo detectado, se conserva cifrado hasta la revisión, con un plazo máximo (24 horas por defecto) |
| Información a los empleados | Pendiente: aviso sobre el registro de su actividad |
