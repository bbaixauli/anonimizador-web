# Evaluación de la limpieza de PDF

Generado el {{FECHA}} con `python -m evaluacion.limpieza`, PyMuPDF {{VERSION}} y Tesseract con datos de español.

## Conclusión

**Es viable eliminar los datos de todos los elementos del PDF, pero no basta con la función de redacción de PyMuPDF.** Hacen falta tres etapas: preparar el documento para que todo su contenido sea localizable, eliminar texto y píxeles, y reconstruir el PDF conservando solo lo imprescindible.

El resultado se refiere al corpus sintético y a datos ya identificados. No mide si la detección los encuentra todos.

## PDF trampa

Cada PDF contiene el dato a la vista y repetido en un elemento distinto. «Fuga» indica dónde sigue el dato después de aplicar cada técnica.

{{TRAMPAS}}

- **Tapar:** dibujar un rectángulo negro encima.
- **Redactar:** función de redacción de PyMuPDF.
- **Redactar y depurar:** lo anterior y su función `scrub`.
- **Limpieza:** el proceso propuesto, en `evaluacion/limpieza/limpieza.py`.
- **Modo seguro:** la limpieza y, además, páginas convertidas en imagen en un PDF nuevo.

## Documentos completos

Medido con las posiciones anotadas en el corpus, sin buscar texto. En los escaneados se indican las zonas que hay que borrar; localizarlas mediante OCR se evalúa en la #4.

{{MEDIDAS}}

## Elementos que requieren un tratamiento específico

| Elemento | Riesgo | Tratamiento |
|---|---|---|
| `ActualText` en el contenido | PyMuPDF extrae ese texto en lugar del visible: se puede ocultar un dato a la detección | Se elimina antes de extraer |
| Capas apagadas | No se extraen ni se redactan | Se activan durante el proceso y después vuelven a su estado, con nombres neutros |
| Texto fuera del recorte o de la hoja | No se extrae por defecto | Se amplía la página durante el proceso |
| Formularios y anotaciones | El valor está fuera del contenido | Se convierten en contenido normal |
| Imágenes en línea | No aparecen en la lista de imágenes | Se convierten en objetos |
| Imágenes recortadas | La parte no visible sigue en el fichero | Se trata la imagen completa |
| QR y códigos de barras | Pueden contener el dato o un enlace al original | Se borran siempre |
| EXIF y otros metadatos de imagen | Siguen al redactar | Todas las imágenes se codifican de nuevo |
| Metadatos, marcadores, adjuntos, scripts, firma, miniaturas y etiquetas | Siguen al redactar | Solo se conservan los elementos de una lista permitida |
| Datos partidos en una celda o entre páginas | Al extraer, se intercala el texto de otras celdas | Se busca también por columnas y en el documento completo |

## Cuándo usar el modo seguro

- El texto está dibujado como trazos vectoriales: no se puede extraer ni buscar. Hace falta aplicar OCR a la página completa.
- La correspondencia entre glifos y caracteres es errónea: el texto extraído no coincide con el visible.
- La limpieza termina con error, por ejemplo porque el texto restante se ha desplazado.
- La verificación encuentra algún valor original.
- Se exige la máxima garantía: con la limpieza normal, las fuentes incrustadas conservan los glifos usados en el original, lo que da pistas sobre sus letras.

El modo seguro **no corrige una detección incompleta**. Si un dato visible no se ha identificado, seguirá en la imagen.

Los dos primeros casos no se detectan todavía de forma automática. Deben resolverse en la #23 y la #28.

## Efectos que hay que explicar al usuario

- El documento deja de estar firmado, y los formularios ya no se pueden rellenar.
- Se pierden enlaces, marcadores, adjuntos y etiquetas de accesibilidad.
- Todos los QR y códigos de barras quedan tapados.
- Un sustituto más largo que el dato se escribe con letra más pequeña.

## Consecuencias para el desarrollo

- **Versión de PyMuPDF (#5):** las versiones 2.0, 2.1 y 2.2 desplazan el texto que sigue a uno eliminado. Las 1.26.4, 1.27.2.3 y 1.28.2 no lo hacen, así que se fija `<2`. El proceso se detiene si el texto restante cambia de sitio.
- **Extracción (#23):** debe respetar las columnas. Si el texto de las celdas llega intercalado al modelo, tampoco podrá reconocer los nombres partidos.
- **Verificación (#29):** no debe usar el mismo método que la limpieza. En esta prueba, el inspector dio por buenos documentos con nombres partidos porque buscaba del mismo modo. Solo se descubrió al comparar con las posiciones anotadas.
- **Valores cortos (#29):** al buscarlos en datos binarios sin tener en cuenta los signos, aparecen por azar.
- **OCR (#24):** Tesseract necesita los datos de español. Al probar solo con los de inglés, leyó mal los nombres y **el dato se quedó en la imagen**. El proceso ahora se niega a continuar sin ellos. Con ellos, llegó a perder la letra de un DNI. Por eso, dentro de las imágenes, el borrado y la verificación **admiten una letra distinta**, o dos en los valores de 16 o más. Con más erratas el dato sigue sin borrarse: las páginas escaneadas necesitan revisión.

## Límites

- No se han probado PDF reales, documentos de cientos de páginas, escritura manuscrita ni fuentes con codificaciones atípicas.
- Los caracteres ocultos dentro de una imagen que el OCR no lea pueden quedar sin borrar si no se indica su zona.
- No se tratan vídeos, modelos 3D ni formularios XFA: se descartan al reconstruir.
