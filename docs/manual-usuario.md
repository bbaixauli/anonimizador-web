# Manual de uso

La aplicación oculta los datos personales de textos y documentos PDF antes de difundirlos o reutilizarlos. Entra con tu usuario y tu contraseña corporativos. Si no ves alguna de las opciones de este manual, tu cuenta no tiene ese permiso: pídelo a quien administre la aplicación.

El enlace «Ayuda» de la cabecera, en todas las páginas y también antes de entrar, lleva a un resumen de este manual con las tareas frecuentes paso a paso y el canal de soporte de tu organización.

> **El resultado siempre debe revisarlo una persona.** La detección combina reglas y un modelo de lenguaje y es muy completa, pero no es infalible. Además, una persona puede ser reconocible por el contexto aunque no aparezca su nombre: eso no lo detecta ninguna herramienta.

## Anonimizar o pseudonimizar

| Procedimiento | Qué hace | Cuándo usarlo |
| --- | --- | --- |
| **Anonimizar** | Oculta cada dato sin que se pueda saber si dos datos ocultos son el mismo | Para publicar: transparencia, sentencias, resoluciones |
| **Pseudonimizar** | Sustituye cada dato siempre por el mismo seudónimo, como `[PER_1]` | Para estudiar o reutilizar documentos sin ver los datos, pero sabiendo que dos menciones son de la misma persona |

Un documento pseudonimizado **sigue conteniendo datos personales** según el RGPD: trátalo como tal.

Formas de ocultar los datos:

- **Anonimizar:**
  - con asteriscos;
  - con una barra negra;
  - con el tipo de dato, como `[PER]`;
  - con datos ficticios distintos en cada aparición.
- **Pseudonimizar:**
  - con el tipo de dato y un número, como `[PER_1]`;
  - con datos ficticios, siempre el mismo para cada dato.

## Un texto

1. En el menú, elige «Anonimizar» y después la tarjeta «Un texto».
2. Pega el texto y elige la forma de ocultar los datos.
3. Elige qué tipos de dato ocultar y, si quieres, excepciones: palabras que no se deben ocultar, como el nombre del organismo.

   La pantalla está en secciones que se pliegan y muestran un resumen de lo elegido: los datos que se ocultan, las excepciones (plegadas al empezar) y las opciones. La aplicación recuerda en tu navegador cómo las dejas. Cada grupo de tipos de dato tiene una casilla «Todos» para marcarlo o desmarcarlo entero, y arriba están «Marcar todos» y «Desmarcar todos».

4. Al terminar, revisa el resultado. Puedes copiarlo o descargarlo.

## Un documento PDF

1. En el menú, elige «Anonimizar» y después la tarjeta «Un documento».
2. Sube el PDF. Se comprueba su contenido: no se aceptan ficheros dañados, cifrados ni de otro tipo, aunque tengan la extensión `.pdf`. El tamaño y el formato se comprueban al momento; el antivirus y el análisis del fichero, mientras sigues con los pasos siguientes. Si el fichero no se admite, lo verás con el motivo y no podrás enviar el trabajo hasta sustituirlo.
3. Elige la forma de ocultar, los tipos de dato y las excepciones, igual que con un texto.
4. Opciones del resultado:
   - **Modo seguro.** Convierte cada página en una imagen. Reduce al mínimo los restos ocultos, pero el documento pierde calidad y deja de ser accesible con un lector de pantalla. Puede añadir una capa de texto para buscar y seleccionar. Úsalo si la limpieza normal falla. La administración puede haberlo hecho obligatorio.
   - **Conservar los códigos QR y de barras.** Por defecto se tapan, porque pueden contener datos personales que no se ven.
   - **Anonimizar las firmas, los logos y los sellos.** Desmarcadas por defecto. Cada uno se tapa en negro con todo lo que hay debajo:
     - las firmas: los recuadros de las firmas electrónicas, con el nombre del firmante y la fecha, y las imágenes de firmas manuscritas;
     - los logos: logotipos y escudos, salvo los que la administración haya permitido, como el de tu organización;
     - los sellos: de registro, de entrada o de empresa.

     Las imágenes las reconoce el modelo con visión: si la aplicación no lo tiene, solo se tapan las firmas electrónicas. En una página escaneada, el modelo indica dónde están de forma aproximada: el recuadro se ajusta a los trazos y se amplía con un margen, así que puede tapar algo de lo que hay alrededor. Comprueba el resultado, porque el modelo puede equivocarse; si pides revisar lo detectado, podrás desmarcar los que no deban ocultarse.
5. Cuando termine, descarga el resultado: `documento-001-anonimizado.pdf` (o `-pseudonimizado`).

Las páginas escaneadas se leen con reconocimiento de texto. Si alguna se lee con poca confianza, el resultado lo avisa: revísala con especial cuidado.

### Qué se hace con el documento

- Los datos detectados **se eliminan del fichero**, no solo se tapan.
- Se eliminan también:
  - los metadatos;
  - los comentarios y los adjuntos;
  - las capas ocultas y el texto invisible;
  - los formularios y el código;
  - las miniaturas y las versiones anteriores.
- Antes de entregarlo, se vuelve a leer el resultado en todos sus elementos, incluidas las imágenes. Si aún aparece algún dato detectado, se entrega con un aviso y la lista de esos datos y de dónde aparecen: **compruébalos antes de usar el resultado**. En lo leído con OCR se admiten erratas, así que algún aviso puede deberse a un texto parecido y no al dato. Si la administración lo ha configurado así, el resultado no se entrega y el trabajo explica qué hacer, normalmente probar con el modo seguro.
- Un documento firmado electrónicamente pierde la firma, porque se modifica.

## Revisar lo detectado

En un texto o en un documento puedes marcar «Revisar lo detectado antes de generar el resultado». La administración puede haberlo hecho obligatorio o no ofrecerlo. No está disponible en los lotes.

1. Cuando termina la detección, el trabajo queda «Pendiente de revisión» y aparece entre tus novedades. Aún no hay resultado.
2. En el trabajo, elige «Revisar lo detectado». La pantalla tiene dos partes, una al lado de la otra en una pantalla ancha y una debajo de la otra en una estrecha:
   - **la vista previa**, con dos pestañas: «Resultado», la que se ve primero, muestra cada página con lo que se oculta sombreado y lo que se deja con un recuadro discontinuo; «Texto» muestra el texto con cada dato seguido de su tipo y de si se oculta o se deja. Los documentos de Office y los textos solo tienen «Texto»;
   - **la lista de datos**. Cada dato aparece una vez, con su tipo, las veces que se repite y si se oculta. Se ven los 50 primeros; «Mostrar más» enseña los siguientes. Puedes buscar un dato escribiendo parte de él, mostrar solo los de un tipo y cambiar el orden: por aparición en el documento, que es el orden por defecto, por tipo, los más repetidos primero o alfabético. El orden que elijas se recuerda para las próximas revisiones.

   Pincha en un dato de la lista para ver sus opciones: sus apariciones se resaltan en la vista previa.

   También puedes decidir desde la vista previa. Con la herramienta «Seleccionar», la de por defecto, pincha en un recuadro de la página o en un dato del texto: se abre una ventana con el dato, su tipo, las veces que aparece, si esa aparición se oculta y el texto que la rodea. Desde ella puedes no ocultar solo esa aparición o volver a ocultarla, no ocultarlo en ninguna u ocultarlo en todas, cambiar su tipo o verlo en la lista. Escape la cierra.
3. Para cada dato decide:
   - **Ocultarlo siempre**, la opción por defecto;
   - **Elegir dónde se oculta**, marcando cada aparición;
   - **No ocultarlo**, si no es un dato que deba ocultarse.

   También puedes cambiar su tipo, por ejemplo de «Lugar» a «Nombres y apellidos». La vista previa cambia al momento.

   Si elegiste anonimizar firmas, logos o sellos, los encontrados aparecen en el apartado plegado «Firmas, logos y sellos», marcados: desmarca los que deban quedar a la vista.
4. Debajo de la lista puedes:
   - **añadir un dato** que no se ha detectado. La forma más rápida es seleccionarlo en la vista previa: en la pestaña «Texto», seleccionándolo con el ratón, o en «Resultado», con la herramienta «Seleccionar texto», arrastrando de la primera palabra a la última. Lo seleccionado se amplía a palabras completas y se abre una ventana que dice cuántas veces aparece en el documento: elige su tipo y pulsa «Añadir solo esta aparición» o «Añadir en todas». También puedes escribirlo en «Añadir un dato que no se ha detectado» (o seleccionarlo en el texto con el teclado y pulsar «Usar lo seleccionado en el texto»), elegir su tipo y añadirlo: así se oculta en todas sus apariciones. Las apariciones se buscan como palabras completas, sin distinguir mayúsculas, y después puedes decidir sobre el dato como sobre los demás;
   - en un documento, **añadir una zona** para eliminar una firma manuscrita, un sello, una fotografía o texto ilegible. Elige la herramienta «Zona en negro» y arrastra con el ratón sobre la página o, con el teclado, indica en «Añadir una zona que hay que eliminar» la página y la zona en porcentajes del ancho y del alto, desde la esquina superior izquierda. Se elimina todo lo que toca la zona, no solo se tapa: el texto, los trazos y los píxeles de las imágenes. Una línea que la atraviesa, como el borde de una tabla, desaparece entera.

   «Deshacer lo último» y «Rehacer» deshacen y rehacen lo añadido. Al añadir, deshacer o rehacer, la pantalla se actualiza sin recargarse: sigues en el mismo sitio.
5. Si decides no ocultar un dato, puedes guardarlo en tu lista de excepciones «Descartados al revisar», para que no se oculte en los próximos trabajos que la usen.
6. «Vista previa» vuelve a mostrar la página con tus decisiones, sin guardar nada. Sin JavaScript es la forma de ver su efecto; con él, la pantalla ya está al día y se conservan la pestaña, la búsqueda y los datos abiertos.
7. «Confirmar y generar el resultado» guarda las decisiones y genera el resultado. No se vuelve a detectar nada.

Lo que decides dejar a la vista no se busca al verificar el resultado: es tu decisión. Todo lo demás, también lo añadido, se trata y se verifica igual que lo detectado.

El original se conserva, cifrado, hasta que confirmas la revisión. Si no la confirmas a las 24 horas, salvo que la administración haya fijado otro plazo, el trabajo se borra y no cuenta para tus límites. También puedes cancelarlo antes.

## Otros formatos

Además de PDF, los asistentes de documento y de lote, y la API, admiten estos formatos. Se reconocen por su contenido. El resultado se entrega en el mismo formato.

| Formato | Cómo se trata |
| --- | --- |
| TXT y Markdown | Como un texto. Se detecta la codificación (UTF-8, UTF-16 o Windows-1252) y el resultado se guarda en la misma; si algún sustituto no cabe en ella, en UTF-8 |
| CSV | Se trata cada celda, pero se analiza todo junto para tener contexto. El resultado conserva el separador, las filas y las columnas. Se comprueba antes de entregarlo |
| Word (DOCX) | El texto se sustituye en el propio documento, que conserva su formato, aunque un dato esté repartido entre fragmentos con distinto formato. Se tratan el cuerpo, las tablas, los encabezados, los pies, las notas, los cuadros de texto y el texto alternativo de las imágenes. Antes se **aceptan los cambios** pendientes y se quitan los comentarios, el texto oculto, las propiedades, los vínculos, las macros, los objetos incrustados, los gráficos y los diagramas; los campos quedan como su texto. Las imágenes se leen con OCR y se tratan como una imagen suelta; las vectoriales (EMF, WMF, SVG) se quitan. El resultado se verifica en todas sus partes. No se admiten documentos con macros (DOCM), ni con contraseña, ni en el formato antiguo (DOC). Cada imagen cuenta como una página para los límites |
| PowerPoint (PPTX) | Como un documento de Word, en cada diapositiva con sus notas, y en los patrones, los diseños, las tablas, los gráficos y los SmartArt. Se quitan las **diapositivas ocultas**, los comentarios, las etiquetas con datos, los vídeos, los sonidos y los objetos incrustados; a los gráficos se les quita la hoja de cálculo con sus datos, y queda lo que se ve. Las imágenes **recortadas se recortan de verdad**: lo que no se veía no queda en el fichero (también en Word). No se admiten presentaciones con macros (PPTM) ni con contraseña |
| Excel (XLSX) | Se lee hoja a hoja, con su nombre, sus celdas fila a fila y, como contexto de cada valor, la **cabecera de su columna**. Las celdas numéricas se leen como se ven (una fecha, como fecha) y, si contienen un dato, pasan a ser texto. Se tratan también los encabezados y pies de página, las formas, los gráficos y los SmartArt. Las **fórmulas se cambian por su último resultado**, para que no permitan recuperar los datos: se avisa siempre, y aparte si el resultado de alguna contenía datos. Se quitan las **hojas ocultas**, los nombres definidos, las validaciones, el formato condicional, los comentarios, las **tablas dinámicas y sus cachés**, los vínculos a otros libros, las conexiones externas, los hipervínculos y los objetos incrustados; las filas y columnas ocultas se muestran. Los gráficos se quedan con sus datos fijos, sin referencias a las hojas. Los nombres de hoja se ajustan a lo que admite Excel. No se admiten libros con macros (XLSM), binarios (XLSB), con contraseña ni en el formato antiguo (XLS) |
| JPG, PNG y TIFF (de varias páginas) | Se lee el texto con OCR y los datos se tapan **en los píxeles**. La imagen se rehace desde cero: no conserva ningún metadato (EXIF, XMP, comentarios ni miniaturas) y se verifica tal como se entrega. La calidad puede bajar un poco |

Las opciones de modo seguro y de capa de texto no se aplican a estos formatos: una imagen se trata siempre en modo seguro. Anonimizar las firmas, los logos y los sellos sí: en Word, Excel y PowerPoint, cada imagen del documento se revisa como una página escaneada. Al revisar lo detectado, las zonas solo se pueden dibujar en un PDF o una imagen.

## Varios documentos: lotes

1. En el menú, elige «Anonimizar» y después la tarjeta «Varios documentos».
2. Sube los documentos, hasta 100, en cualquiera de los formatos admitidos. Puedes subirlos en varias veces con «Subir y elegir más». Cada uno aparece como «Comprobando» mientras se analiza; puedes seguir sin esperar. Si alguno no se admite, aparece con el motivo: quítalo con «Quitar los que no se admiten» antes de enviar el lote. Si envías el lote antes de que terminen las comprobaciones, queda «Comprobando los ficheros» y empieza solo al acabar; si entonces se rechaza alguno, el lote queda «Rechazado» sin procesar ninguno.
3. Elige la configuración, igual que para un documento. Al pseudonimizar, puedes usar el mismo seudónimo para el mismo dato en todos los documentos, o seudónimos distintos en cada uno.
4. Los documentos se procesan de uno en uno o de dos en dos, para no retrasar a las demás personas. Puedes cerrar la página: el trabajo continúa.
5. Al terminar, descarga un ZIP con:
   - los documentos que han superado la verificación, nombrados por su posición en el lote;
   - un informe con el resultado de cada uno.

   Si alguno falla, el resto se entrega igualmente.

## Mis trabajos

«Mis trabajos» muestra tus trabajos, con su estado y cuándo se borran. El menú indica cuántos han terminado desde la última vez que los consultaste. Si la administración lo ha activado, recibes también un correo, sin ningún dato del documento.

La lista muestra 25 trabajos por página; puedes elegir 10, 25, 50 o 100 en «Filas por página». Pulsa el título de una columna para ordenar por ella y vuelve a pulsarlo para invertir el orden. Lo mismo vale para las demás tablas de la aplicación.

- Los **resultados se borran** a las 24 horas de terminar, salvo que la administración haya fijado otro plazo. Descárgalos antes.
- Puedes **borrar** un trabajo antes de que caduque.
- Para **repetir** un trabajo con la misma configuración hay que volver a subir los documentos: los originales se borran siempre al terminar.

## Tabla de correspondencias

Al pseudonimizar, las personas con permiso pueden descargar la tabla que relaciona cada seudónimo con el dato original. Contiene los datos personales del documento:

- no la guardes junto al resultado ni la envíes con él;
- bórrala cuando ya no la necesites;
- se borra sola a los 30 días, salvo que la administración haya fijado otro plazo.

Cada descarga queda registrada.

## Mis ajustes

- **Perfiles:** guardan una configuración (tipos de dato y excepciones) para no elegirla cada vez.
- **Listas de excepciones:** términos que no se deben ocultar nunca, como nombres de organismos o de cargos públicos.
- **Tipos de dato propios:** por ejemplo, el número de expediente de tu unidad. Se definen con ejemplos, palabras o una expresión regular. Puedes probarlos antes de usarlos.

Si la administración ha activado el modo oscuro, la aplicación se ve en colores oscuros cuando tu equipo o tu navegador están en modo oscuro.

## Consumo y límites

En «Mis trabajos → Consulta tu consumo y tus límites» ves los documentos, las páginas y los tokens del modelo que has usado hoy y este mes, y los límites que se aplican. Un documento que falla no cuenta.

## API para otras aplicaciones

Si la administración la ha activado, en «Mis trabajos → Tokens de la API» puedes crear un token para que otra aplicación envíe lotes en tu nombre. La configuración (qué ocultar y cómo) se fija al crear el token y no se puede cambiar.

- El token se muestra **una sola vez**: cópialo y guárdalo en un lugar seguro.
- Puedes limitarlo a unas direcciones IP y a un número de documentos al día o al mes.
- Revócalo en cuanto deje de hacer falta o si crees que alguien lo conoce.
- Si entras con la cuenta de la organización, tus tokens dejan de funcionar si pasas un tiempo sin entrar en la aplicación (la página de tokens dice cuánto), y vuelven a funcionar en cuanto entras.
- La documentación técnica está en la página «Cómo usar la API».

## Privacidad

- La aplicación no guarda el contenido de los documentos más allá de lo necesario para entregarte el resultado.
- La auditoría registra quién hace cada operación, pero nunca el contenido, los datos detectados ni los nombres de los ficheros.
- Lo consulta solo el personal de auditoría.
