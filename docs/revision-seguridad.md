# Revisión de seguridad y accesibilidad

Revisión previa a la puesta en servicio (medida mp.sw.2 del ENS), hecha el 15 de diciembre de 2026 sobre la versión que cierra la issue #37. Las comprobaciones automáticas se repiten en cada cambio en la integración continua. Esta revisión no sustituye a la auditoría del ENS ni a una prueba de intrusión independiente, que se recomienda antes de abrir la aplicación a toda la organización.

## Resultado

| Comprobación | Herramienta | Resultado | En la integración continua |
| --- | --- | --- | --- |
| Vulnerabilidades conocidas en las dependencias de Python | pip-audit | Ninguna | Sí, y semanalmente |
| Vulnerabilidades en la imagen (sistema y paquetes) | Trivy, altas y críticas con solución | 14, corregidas (ver abajo) | Sí |
| Secretos en la imagen | Trivy | 2 falsos positivos, eliminados (ver abajo) | Sí |
| Análisis estático del código | Bandit | Ninguna de gravedad media o alta. Las de gravedad baja se han revisado y no son problemas (ver abajo) | No |
| Configuración de seguridad de Django | `manage.py check --deploy` | Sin avisos | Sí |
| TLS del proxy | curl | Solo TLS 1.2 y 1.3; HTTP redirige a HTTPS; HSTS de un año | Sí |
| Supervisión no publicada | curl | `/metricas/` y `/salud/servicios/` responden 404 a través del proxy y sin token | Sí |
| Copia y restauración | Scripts de `docker/copias` | Se restaura en una instalación nueva y se leen los datos cifrados | Sí |
| Accesibilidad | axe-core con Playwright en las pantallas principales de cada función (acceso, asistentes, resultados, trabajos, ajustes, configuración, auditoría, cuadro de mando), muchas a 1280 y 320 px | Sin infracciones de las reglas de WCAG 2.2 AA que axe comprueba. Falta una revisión manual con lector de pantalla | Sí |
| Carga prevista | `evaluacion/carga` | Ver [despliegue.md](despliegue.md#capacidad) | No: necesita la instalación completa |

### Vulnerabilidades corregidas en la imagen

- **Sistema** (`libc6`, `openssl`, `libzstd1`): la imagen base de Python no incluía todavía las actualizaciones de seguridad de Debian. Ahora se instalan al construir (`apt-get upgrade`).
- **Paquetes de Python** (`urllib3`, `msgpack`, `setuptools`): no son dependencias de la aplicación. Son copias que `pip` lleva dentro en la imagen base. La aplicación no usa pip al ejecutarse, así que se desinstala.
- **Secretos:** las claves privadas que se detectaron eran certificados de prueba del paquete `python-ldap` (`slapdtest`). No se usan y se eliminan de la imagen.

Hay que reconstruir la imagen periódicamente para incorporar las actualizaciones nuevas (ver [despliegue.md](despliegue.md#actualización)).

### Avisos de Bandit revisados

| Aviso | Dónde | Por qué no es un problema |
| --- | --- | --- |
| B404, B603, B607 `subprocess` | `motor/ocr.py`, `motor/aislado.py` | Se ejecutan `tesseract` y el propio intérprete con argumentos fijos, sin shell y sin datos del usuario en la orden. El documento se pasa por la entrada estándar |
| B105 contraseña escrita en el código | `api/v1.py` | Son mensajes de error que contienen la palabra «token» |

## Controles revisados

Se revisan los riesgos del OWASP Top 10 (2021) que afectan a la aplicación:

| Riesgo | Control |
| --- | --- |
| A01 Control de acceso | Todo exige sesión salvo el acceso, la accesibilidad y el estado básico. Permisos por rol comprobados en cada vista. Cada persona solo ve sus trabajos: se prueba con otra cuenta en los tests de cada pantalla. Los tokens de la API solo ven sus lotes |
| A02 Criptografía | AES-256-GCM con contexto por registro para todo lo que puede contener datos personales, con claves fuera de la base de datos y renovables. Solo se guarda el hash de los tokens. TLS 1.2 o superior. LDAP cifrado, con aviso si no lo está |
| A03 Inyección | ORM de Django y consultas parametrizadas. Los documentos se leen en un proceso aparte, sin las claves y con límites. El texto del documento va delimitado con una marca aleatoria en las peticiones al modelo, y una respuesta que no sigue el esquema detiene el proceso. El CSV exportado neutraliza las fórmulas |
| A04 Diseño inseguro | Si algo falla, no se entrega el resultado. La verificación final es independiente del proceso que elimina los datos. Si encuentra datos detectados, según la configuración se entrega con un aviso y la lista de esos datos, guardada cifrada, o no se entrega |
| A05 Configuración | Valores seguros por defecto. No arranca sin los secretos. Contenedores sin privilegios y de solo lectura. Red interna para los datos. Política de contenido sin `unsafe-inline` ni `unsafe-eval` |
| A06 Componentes vulnerables | pip-audit, Trivy y Dependabot |
| A07 Autenticación | Directorio corporativo, límite de intentos por persona y por dirección, sesiones con caducidad por inactividad y duración máxima. **Sin segundo factor:** depende del directorio (decisión pendiente, op.acc.6) |
| A08 Integridad | Dependencias fijadas con hash. Acciones de GitHub fijadas por SHA. Imágenes de terceros por versión o resumen |
| A09 Registro y vigilancia | Auditoría de solo inserción, métricas, alertas y líneas `ALERTA` en el log |
| A10 SSRF | La aplicación solo se conecta a direcciones fijadas en el entorno (LiteLLM, LDAP, SMTP, ClamAV) |

## Medidas del ENS

El estado actualizado está en [ens-proteccion-datos.md](ens-proteccion-datos.md#medidas-del-ens).

## Pendiente de decidir

Estas decisiones corresponden a la organización:

- el segundo factor de autenticación;
- la activación del antivirus;
- el uso de LDAP sin cifrar;
- la categoría del sistema.

Y esta comprobación queda por hacer:

- la revisión manual de la accesibilidad con un lector de pantalla y solo con el teclado, antes de publicar la declaración de accesibilidad definitiva.
