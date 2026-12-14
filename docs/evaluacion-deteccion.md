# Evaluación de la detección

Generado el 14/12/2026 con `python -m evaluacion.deteccion`. Al repetir la evaluación se sobrescribe.

Muestra: 4 casos, 5 documentos por caso como máximo, 10,0 páginas equivalentes de 3.000 caracteres y 508 datos personales.

## Resumen

| Estrategia | Modelo, fragmento/solape | Exhaustividad | Tipo correcto | Precisión | Negativos marcados | Casos fallidos |
|---|---|---|---|---|---|---|
| Reglas, umbral 0.5 | — | 67,5 % | 100,0 % | 98,8 % | 4/104 | 0 |
| Reglas, umbral 0.7 | — | 67,5 % | 100,0 % | 100,0 % | 0/104 | 0 |
| Reglas, umbral 0.9 | — | 43,5 % | 100,0 % | 100,0 % | 0/104 | 0 |

- **Exhaustividad:** datos cubiertos por completo, con cualquier infotipo. Un dato no cubierto es una fuga.
- **Tipo correcto:** de los cubiertos, los que tienen asignado su infotipo.
- **Precisión:** detecciones que corresponden a un dato de ese infotipo.
- **Negativos marcados:** textos que parecen datos personales, no lo son y se han detectado.
- **Casos fallidos:** el modelo no dio una respuesta válida. Cuentan como nada detectado.

## Modelo pendiente de evaluar

Esta ejecución solo incluye reglas. Faltan la comparación de modelos y la elección de fragmento. Las instrucciones están en `evaluacion/deteccion/README.md`.

## Detalle por infotipo: Reglas, umbral 0.5

| Infotipo | Datos | Exhaustividad | Objetivo | Cumple | Tipo correcto | Precisión |
|---|---|---|---|---|---|---|
| PERSONA | 160 | 16,8 % | 95,0 % | **no** | 100,0 % | 100,0 % |
| EMAIL | 16 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| TELEFONO | 16 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| DOMICILIO | 24 | 100,0 % | 95,0 % | sí | 100,0 % | 100,0 % |
| CODIGO_POSTAL | 12 | 100,0 % | 95,0 % | sí | 100,0 % | 100,0 % |
| DNI | 96 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| NIE | 8 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| CIF | 12 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| PASAPORTE | 8 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| NSS | 8 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| IBAN | 8 | 100,0 % | 99,0 % | sí | 100,0 % | 66,6 % |
| CCC | 8 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| TARJETA | 4 | 100,0 % | 99,0 % | sí | 100,0 % | 100,0 % |
| ORGANIZACION | 20 | 100,0 % | 90,0 % | sí | 100,0 % | 100,0 % |
| URL | 8 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| CSV | 8 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| FECHA_NACIMIENTO | 8 | 100,0 % | 95,0 % | sí | 100,0 % | 100,0 % |
| FECHA | 36 | 100,0 % | 90,0 % | sí | 100,0 % | 100,0 % |
| LUGAR | 32 | 0,0 % | 90,0 % | **no** | — | — |
| EXPEDIENTE | 4 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| EMPLEADO | 4 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| HISTORIA_CLINICA | 4 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |
| MATRICULA | 4 | 100,0 % | 98,0 % | sí | 100,0 % | 100,0 % |

Los objetivos son una propuesta pendiente de validar. Con pocos datos por infotipo, un solo fallo cambia mucho el porcentaje.

## Errores

Datos no cubiertos:

- LUGAR: Lleida (×11)
- LUGAR: Logroño (×7)
- LUGAR: Málaga (×3)
- LUGAR: Ávila (×3)
- LUGAR: València (×3)
- LUGAR: A Coruña (×2)
- PERSONA: Jordi (×2)
- LUGAR: San Sebastián (×2)
- PERSONA: VÁZQUEZ PEÑA, MÓNICA (×2)
- PERSONA: BLANCO NÚÑEZ, JOSÉ LUIS (×2)
- PERSONA: José Luis (×2)
- PERSONA: Jordi Rosell Llorens (×1)
- PERSONA: María José Rosell Del Río (×1)
- PERSONA: Uxía Castiñeira Sánchez-Mora (×1)
- PERSONA: José Luis Del Río García (×1)
- … y 122 más

Detecciones incorrectas:

- IBAN: ES00 0000 0000 0000 0000 0000 (×4)

## Límites de esta evaluación

- Las reglas y el corpus tienen el mismo origen, así que **los resultados de las reglas son optimistas**. Confirman que funcionan con los formatos previstos, no su acierto con documentos reales.
- El corpus procede de cinco plantillas con pocos nombres, empresas y vías distintos.
- Antes de fijar los objetivos conviene evaluar con documentos reales anotados, dentro de la red de la organización y sin guardarlos en el repositorio.
- Se evalúa sobre texto limpio: los errores de OCR se miden aparte.
