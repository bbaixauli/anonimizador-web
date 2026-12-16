# Apariencia

La sección «Apariencia» de la configuración adapta la aplicación a la identidad de cada organización sin tocar el código: el nombre, los colores, los tipos de letra y los textos del pie y de la página de acceso. Los valores por defecto son genéricos.

## Cómo funciona

- Los estilos (`nucleo/static/nucleo/estilo.css`) solo usan variables CSS (`--color-*`, `--fuente` y `--fuente-mono`). Los fondos suaves de los avisos y el resaltado del resultado se calculan a partir de ellas.
- La aplicación sirve esas variables, con los valores guardados, en `/apariencia/tema.css`. La dirección lleva la versión, y el navegador conserva el fichero hasta que cambia.
- La política de contenido no admite estilos dentro de la página. Por eso no se acepta CSS escrito a mano:
  - los colores deben tener la forma `#RRGGBB`;
  - los tipos de letra, una lista de nombres separados por comas.
- **Contraste:** al guardar se comprueba el contraste de cada pareja de colores que se ve en la aplicación, según WCAG 2.1 AA: 4,5:1 para el texto y 3:1 para los bordes de los controles y el foco. Si alguna no llega, no se guarda nada y se indica cuál falla. La página muestra la tabla de contrastes de los colores guardados.
- «Restaurar los valores por defecto» vuelve a la apariencia con la que se instala la aplicación.
- Cada cambio queda en la auditoría.

Los tipos de letra no se descargan: deben estar instalados en los equipos. Se escribe una lista, del preferido al de respaldo.

## Logotipo y favicon

En la misma página se suben el logotipo de la cabecera y el favicon de la pestaña del navegador: SVG, PNG o WebP, de hasta 200 KB.

- **Logotipo:** se muestra a 40 píxeles de alto delante del nombre de la aplicación, con un separador. Como va sobre el color de la cabecera, debe ser la versión en negativo. Su texto alternativo es el campo «Texto alternativo del logotipo» o, si está vacío, la organización.
- **PNG y WebP:** se vuelven a codificar, sin metadatos.
- **SVG:** se limpia antes de guardarlo. Solo quedan los elementos de dibujo y sus atributos; se quitan los scripts, `foreignObject`, los atributos `on*`, los enlaces que no apuntan al propio documento, `@import` y `url()` externas. Las entidades y la DTD no se procesan.
- **Cómo se sirven las imágenes:** en `/apariencia/logo` y `/apariencia/favicon`, con `X-Content-Type-Options: nosniff` y una política de contenido `sandbox` que impide ejecutar nada aunque se abran directamente. La dirección lleva la versión, como el tema.

## Valores para el Ayuntamiento de Valladolid

Proceden del *Manual de estilos para aplicaciones internas* del Ayuntamiento (secciones 2.4, 3.1 y 3.3), basado en su Manual de Identidad Corporativa. Cumplen todos los contrastes (se comprueba en `tests/test_apariencia.py`).

| Campo | Valor |
| --- | --- |
| Nombre de la aplicación | Anonimizador |
| Organización | Ayuntamiento de Valladolid |
| Color de la cabecera | `#980046` (Pantone 221) |
| Color de marca | `#980046` |
| Color de marca oscuro | `#4e1036` (Pantone 511) |
| Texto sobre la marca y la cabecera | `#ffffff` |
| Enlaces | `#7a0038` |
| Color de marca suave | `#fbeff4` |
| Texto | `#1f1a1c` |
| Texto secundario | `#5c5458` |
| Borde de los controles | `#8a8286` |
| Líneas separadoras | `#d9d3d6` (el manual no lo fija: es un gris cálido decorativo) |
| Fondo | `#ffffff` |
| Fondo alternativo | `#f6f3f4` |
| Foco | `#005fcc` |
| Error | `#b3261e` |
| Éxito | `#1e6b3a` |
| Advertencia | `#8a5a00` |
| Información | `#0b5c8a` |
| Tipo de letra | `"Trebuchet MS", "Segoe UI", Arial, sans-serif` |
| Tipo de letra monoespaciado | `Consolas, "Courier New", monospace` |
| Unidad responsable | La que figure en el organigrama oficial |
| Canal de soporte | El del servicio de informática |
| Texto alternativo del logotipo | Ayuntamiento de Valladolid |
| Logotipo | El escudo oficial en SVG, versión en negativo (blanco) y en una línea, descargado de la [página de identidad corporativa](https://www.valladolid.es/es/temas/hacemos/identidad-corporativa). No se incluye en el repositorio: lo sube el Ayuntamiento. El manual pide al menos 40 píxeles de alto para el identificador con texto y que no se deforme ni se recoloree |
| Favicon | El escudo en color, cuadrado |
| Aviso en la página de acceso | Por ejemplo: «Sistema de uso exclusivo para fines municipales. La actividad queda registrada.» (manual, 6.1) |

Según el manual:

- los colores del escudo no se usan en la interfaz;
- la tipografía Shelley Allegro BT no se usa en aplicaciones;
- no se usan los logotipos «en tu corazón» ni «VA!».
