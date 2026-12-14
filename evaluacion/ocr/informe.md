# Evaluación del OCR

Generado el {{FECHA}} con `python -m evaluacion.ocr`. Muestra: {{PAGINAS}} páginas escaneadas del corpus sintético, con {{DATOS}} datos personales.

## Conclusión

**Tesseract sabe dónde está cada dato, pero no siempre lo lee bien.** Con la página enderezada, alguna palabra leída cubre el {{SITUADOS}} de los datos. Sin embargo, una sola letra equivocada basta para no reconocer un DNI o un correo.

Estrategia recomendada:

1. **Corregir siempre la página** antes del OCR: orientación, inclinación y tamaño.
2. **Tesseract aporta siempre las posiciones.** El modelo con visión, si está disponible, aporta una segunda lectura del texto.
3. **Buscar los datos en ambas lecturas.** La del modelo se añade; nunca sustituye a la de Tesseract.
4. **Admitir erratas al buscar** un valor ya conocido, tanto al borrar como al verificar.
5. **Sin modelo con visión, exigir revisión** de las páginas escaneadas.

## Comparación

{{COMPARACION}}

- **Datos leídos:** el valor exacto aparece en la lectura, sin contar espacios, signos, tildes ni mayúsculas.
- **Datos borrables:** además, tapar esas palabras oculta al menos el 97 % de la tinta del dato.
- **Admitiendo erratas:** acepta una letra distinta, o dos en valores de 16 o más. Solo sirve para buscar valores que ya se conocen.
- **Lectura perfecta (simulada):** usa el texto real en lugar de un modelo. Indica el máximo que puede alcanzar la combinación, no el resultado de ningún modelo.

### Datos borrables según la calidad

{{CALIDADES}}

Tesseract y la corrección tardan {{SEGUNDOS}} segundos por página (mediana), con varias páginas en paralelo.

{{MODELOS}}

## Cuándo pedir ayuda al modelo o a una persona

Tesseract indica la confianza de cada palabra. La tabla muestra cuántos datos se avisarían si se revisan los que contienen alguna palabra por debajo de cada umbral.

{{CONFIANZA}}

Ningún umbral avisa de todos los errores: algunos se leen mal con mucha confianza, como una `l` leída como `1`. La confianza media de la página distingue aún peor los casos. Por eso, si hay un modelo con visión, conviene usarlo en **todas** las páginas escaneadas y no solo en las dudosas.

## Qué hacer si el texto del modelo no se puede situar

Se aplica la primera opción posible:

| Situación | Zona que se tapa |
|---|---|
| La palabra se parece a una leída por Tesseract | La de esa palabra |
| No tiene equivalente, pero sí sus vecinas | Todo el hueco entre ellas |
| No hay hueco entre las vecinas | La línea completa |
| La línea no está en la lectura de Tesseract | Ninguna: si contiene un dato, **el documento no se entrega** sin revisión manual |

Las coordenadas del modelo no se usan para borrar. Pueden ayudar a quien revise a encontrar la línea.

## Consecuencias para el desarrollo

- **OCR (#24):** incluir la corrección de la página. Sin ella no se lee ningún dato de las páginas giradas.
- **Reglas (#13):** tener en cuenta las confusiones del OCR. La `@` se lee como `E`, `G` o `Q`, y la letra final de un DNI en minúscula, como una cifra. El dígito de control permite proponer la corrección.
- **Visión (#25):** cambiar el modo «solo páginas con baja confianza», porque dejaría pasar errores.
- **Verificación (#29):** buscar también valores con erratas en las páginas con imágenes.
- **Visor (#38):** mostrar la confianza y destacar las palabras dudosas.

## Límites

- Los escaneados son simulados, con una sola tipografía y letra de imprenta. Los reales pueden dar peores resultados.
- No hay escritura manuscrita, documentos en lenguas cooficiales ni fotografías de documentos.
- Se busca el valor real del dato. En la aplicación, el detector recibe el texto con erratas y además tiene que reconocerlo.
- Los datos partidos entre dos páginas no se miden.
