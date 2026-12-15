import io

import pymupdf
import pytest
from PIL import Image

from motor.aislado import ejecutar
from motor.extraccion import ANOTACION, FORMULARIO, OCULTO, VISIBLE, Extraido, _ilegible, extraer


def documento(*paginas):
    """Cada página es una función que dibuja en ella."""
    doc = pymupdf.open()
    for dibujar in paginas:
        dibujar(doc.new_page())
    return doc


def extraido(doc) -> Extraido:
    return Extraido(extraer(doc.tobytes()))


def imagen(ancho=400, alto=300) -> bytes:
    salida = io.BytesIO()
    Image.new("RGB", (ancho, alto), "lightgray").save(salida, "PNG")
    return salida.getvalue()


def zonas(e: Extraido, valor: str):
    i = e.texto.index(valor)
    return e.zonas(i, i + len(valor))


def tachar_y_leer(doc, e: Extraido, valor: str) -> str:
    for z in zonas(e, valor):
        doc[z.pagina].add_redact_annot(z.caja)
    for p in doc:
        p.apply_redactions()
    return " ".join(p.get_text() for p in doc)


# --- Orden de lectura


def test_dos_columnas_se_leen_por_separado():
    def columnas(p):
        for i in range(4):
            p.insert_text((50, 80 + i * 14), f"Izquierda {i}")
            p.insert_text((320, 80 + i * 14), f"Derecha {i}")

    e = extraido(documento(columnas))
    assert e.texto == (
        "Izquierda 0\nIzquierda 1\nIzquierda 2\nIzquierda 3\n\nDerecha 0\nDerecha 1\nDerecha 2\nDerecha 3"
    )


def test_tabla_por_filas():
    xs, ys = [50, 200, 350, 500], [100, 130, 160]

    def tabla(p):
        for x in xs:
            p.draw_line((x, 100), (x, 160))
        for y in ys:
            p.draw_line((50, y), (500, y))
        for i, fila in enumerate([["Nombre", "DNI", "Ciudad"], ["Ana Ruiz", "12345678Z", "Ávila"]]):
            for j, celda in enumerate(fila):
                p.insert_text((xs[j] + 5, ys[i] + 20), celda)
        p.insert_text((50, 220), "Fin.")

    e = extraido(documento(tabla))
    assert e.texto == "Nombre\n\nDNI\n\nCiudad\n\nAna Ruiz\n\n12345678Z\n\nÁvila\n\nFin."


# --- Datos partidos


def test_palabra_partida_por_un_guion():
    def partida(p):
        p.insert_text((50, 100), "Lo firma Ana Fernán-")
        p.insert_text((50, 114), "dez Ruiz.")

    doc = documento(partida)
    e = extraido(doc)
    assert e.texto == "Lo firma Ana Fernández Ruiz."
    assert len(zonas(e, "Fernández")) == 2  # una por línea
    resto = tachar_y_leer(doc, e, "Ana Fernández Ruiz")
    assert "Fern" not in resto and "dez" not in resto and "-" not in resto


def test_frase_que_sigue_en_la_pagina_siguiente():
    e = extraido(
        documento(
            lambda p: p.insert_text((50, 800), "Comparece Ana"), lambda p: p.insert_text((50, 80), "Ruiz.")
        )
    )
    assert e.texto == "Comparece Ana\nRuiz."
    assert [z.pagina for z in zonas(e, "Ana\nRuiz")] == [0, 1]
    e = extraido(
        documento(lambda p: p.insert_text((50, 80), "Fin."), lambda p: p.insert_text((50, 80), "Otra."))
    )
    assert e.texto == "Fin.\n\nOtra."


# --- Posiciones


@pytest.mark.parametrize("giro", [0, 90, 180, 270])
def test_cada_dato_se_traduce_en_zonas_que_lo_tachan(giro):
    def pagina(p):
        p.insert_text((72, 100), "Firmado: Ana Ruiz, DNI 12345678Z.")
        p.set_rotation(giro)

    doc = documento(pagina)
    e = extraido(doc)
    assert e.paginas[0]["rotacion"] == giro
    [zona] = zonas(e, "12345678Z")
    assert zona.pagina == 0 and zona.origen == VISIBLE
    resto = tachar_y_leer(doc, e, "12345678Z")
    assert "12345678Z" not in resto and "Ana Ruiz" in resto


def test_separadores_sin_posicion():
    e = extraido(documento(lambda p: (p.insert_text((50, 80), "Uno"), p.insert_text((50, 200), "Dos"))))
    assert e.texto == "Uno\n\nDos"
    assert e.posiciones[3] is None and e.posiciones[4] is None and e.posiciones[5] is not None
    assert e.zonas(3, 5) == []


# --- Formularios y anotaciones


def test_formularios_y_anotaciones():
    def pagina(p):
        p.insert_text((50, 80), "Solicitud")
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, "nombre", "Luis Gómez"
        w.rect = pymupdf.Rect(50, 200, 250, 220)
        p.add_widget(w)
        a = p.add_text_annot((300, 300), "Revisar con Marta Pérez")
        a.set_info(title="Pedro Sanz")
        a.update()

    e = extraido(documento(pagina))
    # El valor está en el campo y también en su aspecto en la página: se analizan los dos.
    i = e.texto.rindex("Luis Gómez")
    assert {z.origen for z in e.zonas(i, i + 10)} == {FORMULARIO}
    origenes = {z.origen for v in ("Marta Pérez", "Pedro Sanz") for z in zonas(e, v)}
    assert origenes == {ANOTACION}
    [z] = zonas(e, "Marta Pérez")
    assert z.caja[0] >= 299


# --- Clasificación de las páginas


def test_pagina_textual():
    e = extraido(documento(lambda p: p.insert_text((50, 80), "Texto normal de una página con contenido.")))
    assert e.paginas[0]["tipo"] == "textual" and e.paginas[0]["ocr"] == [] and e.necesita_ocr() == []


def test_pagina_escaneada():
    def escaneada(p):
        p.insert_image(p.rect, stream=imagen())

    e = extraido(documento(escaneada))
    assert e.paginas[0]["tipo"] == "escaneada"
    assert e.paginas[0]["ocr"] == [[0, 0, 595, 842]] and e.necesita_ocr() == [0]


def test_pagina_escaneada_con_capa_de_texto_invisible():
    def escaneada(p):
        p.insert_image(p.rect, stream=imagen())
        p.insert_text((50, 80), "Texto reconocido de Ana Ruiz", render_mode=3)

    e = extraido(documento(escaneada))
    assert e.paginas[0]["tipo"] == "escaneada" and "texto_oculto" in e.paginas[0]["motivos"]
    # El texto invisible también se analiza: está en el fichero.
    assert {z.origen for z in zonas(e, "Ana Ruiz")} == {OCULTO}


def test_pagina_mixta_procesa_texto_e_imagenes():
    caja = pymupdf.Rect(50, 300, 350, 500)

    def mixta(p):
        p.insert_text((50, 80), "Informe con una imagen que puede contener datos.")
        p.insert_image(caja, stream=imagen())

    e = extraido(documento(mixta))
    assert e.paginas[0]["tipo"] == "mixta"
    assert e.paginas[0]["ocr"] == [[66.67, 300, 333.33, 500]]  # la imagen, que conserva su proporción
    assert "Informe" in e.texto


def test_icono_pequeno_no_requiere_ocr():
    def pagina(p):
        p.insert_text((50, 80), "Texto de la página con un logotipo pequeño.")
        p.insert_image(pymupdf.Rect(500, 20, 530, 50), stream=imagen(30, 30))

    assert extraido(documento(pagina)).paginas[0]["tipo"] == "textual"


def test_texto_tapado_por_una_imagen_y_fuera_de_la_pagina():
    def pagina(p):
        p.insert_text((50, 80), "Texto visible de la página, suficiente para que sea textual.")
        p.insert_text((50, 300), "Tapado por la imagen")
        p.insert_image(pymupdf.Rect(40, 280, 300, 320), stream=imagen(260, 40))
        p.insert_text((50, 900), "Fuera de la página")

    e = extraido(documento(pagina))
    assert {z.origen for z in zonas(e, "Tapado")} == {OCULTO}
    assert {z.origen for z in zonas(e, "Fuera")} == {OCULTO}
    assert "texto_oculto" in e.paginas[0]["motivos"]


def test_pagina_recortada_y_girada():
    def pagina(p):
        p.insert_text((100, 100), "Dentro del recorte")
        p.insert_text((100, 750), "Fuera del recorte")
        p.set_cropbox(pymupdf.Rect(50, 50, 550, 600))
        p.set_rotation(90)

    doc = documento(pagina)
    e = extraido(doc)
    assert e.paginas[0]["visible"] == [0, 0, 500, 550]
    assert {z.origen for z in zonas(e, "Dentro")} == {VISIBLE}
    assert {z.origen for z in zonas(e, "Fuera")} == {OCULTO}
    for z in zonas(e, "Dentro") + zonas(e, "Fuera"):
        doc[0].add_redact_annot(z.caja)
    doc[0].apply_redactions()
    resto = doc[0].get_text("text", clip=pymupdf.INFINITE_RECT())
    assert "Dentro" not in resto and "Fuera" not in resto and "recorte" in resto


def test_texto_convertido_en_trazos():
    def trazos(p):
        for i in range(250):
            p.draw_line((50 + i, 100), (52 + i, 110))

    e = extraido(documento(trazos))
    assert e.paginas[0]["tipo"] == "escaneada" and e.paginas[0]["motivos"] == ["trazos"]
    assert e.necesita_ocr() == [0]


def test_pagina_en_blanco():
    e = extraido(documento(lambda p: None))
    assert e.paginas[0]["tipo"] == "vacia" and e.necesita_ocr() == []


def test_caracteres_ilegibles():
    assert _ilegible("�") and _ilegible("") and _ilegible("\x01")
    assert not _ilegible("á") and not _ilegible("€")


def test_en_el_proceso_aislado():
    doc = documento(lambda p: p.insert_text((50, 80), "Hola, Ana."))
    r = ejecutar("motor.extraccion:extraer", doc.tobytes(), memoria_mb=1024, segundos=30)
    assert r["texto"] == "Hola, Ana." and len(r["posiciones"]) == len(r["texto"])
