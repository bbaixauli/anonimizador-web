import io

import numpy as np
import pikepdf
import pymupdf
import pytest
from PIL import Image

from motor.aislado import ejecutar
from motor.analisis import Hallazgo
from motor.extraccion import Extraido, extraer, tachaduras
from motor.redaccion import preparar, tachar


def documento(*paginas) -> bytes:
    doc = pymupdf.open()
    for dibujar in paginas:
        dibujar(doc.new_page())
    return doc.tobytes()


def procesar(datos: bytes, valores: dict[str, str]) -> tuple[bytes, dict, Extraido]:
    """Prepara, extrae, tacha cada valor con su sustituto y devuelve el PDF resultante."""
    _info, preparado = preparar(datos)
    e = Extraido(extraer(preparado))
    hallazgos, sustitutos = [], []
    for valor, sustituto in valores.items():
        i = e.texto.index(valor)
        hallazgos.append(Hallazgo(i, i + len(valor), "X", valor, 1.0, "prueba"))
        sustitutos.append(sustituto)
    orden = sorted(range(len(hallazgos)), key=lambda k: hallazgos[k].inicio)
    informe, salida = tachar(
        preparado, tachaduras=tachaduras(e, [hallazgos[k] for k in orden], [sustitutos[k] for k in orden])
    )
    return salida, informe, e


def texto(datos: bytes) -> str:
    with pymupdf.open(stream=datos) as doc:
        return " ".join(p.get_text("text", clip=pymupdf.INFINITE_RECT()) for p in doc)


def tramos(datos: bytes):
    with pymupdf.open(stream=datos) as doc:
        return [
            (s["text"], pymupdf.Rect(s["bbox"]), s["size"])
            for b in doc[0].get_text("dict")["blocks"]
            for linea in b.get("lines", ())
            for s in linea["spans"]
        ]


def linea(texto_, y=100, size=11):
    return lambda p: p.insert_text((72, y), texto_, fontsize=size)


# --- Texto


def test_el_texto_original_desaparece_y_se_escribe_el_sustituto():
    salida, informe, _e = procesar(documento(linea("Comparece Ana Ruiz, con DNI 12345678Z, en Ávila.")),
                                   {"Ana Ruiz": "[PER_1]", "12345678Z": "[DNI_1]"})  # fmt: skip
    resto = texto(salida)
    assert "Ana" not in resto and "Ruiz" not in resto and "12345678Z" not in resto
    assert "Comparece" in resto and "en Ávila." in resto
    assert "[PER_1]" in resto and "[DNI_1]" in resto
    assert informe["zonas"] == 2 and informe["avisos"] == []


def test_el_sustituto_no_invade_lo_vecino():
    salida, _i, e = procesar(documento(linea("Firma: Ana, y sigue el texto.")), {"Ana": "[PERSONA_12345]"})
    i = e.texto.index("Ana")
    [zona] = e.zonas(i, i + 3)
    [(_t, caja, size)] = [x for x in tramos(salida) if x[0] == "[PERSONA_12345]"]
    assert caja.x0 >= zona.caja[0] - 0.5 and caja.x1 <= zona.caja[2] + 0.5
    assert size < 11  # se reduce para que quepa


def test_mismo_cuerpo_de_letra_si_cabe():
    salida, _i, _e = procesar(
        documento(linea("Nombre: Bartolomé Fernández.", size=10)), {"Bartolomé Fernández": "[PER]"}
    )
    [(_t, _caja, size)] = [x for x in tramos(salida) if x[0] == "[PER]"]
    assert size == pytest.approx(10, abs=0.1)


def test_un_sustituto_minusculo_genera_un_aviso():
    _s, informe, _e = procesar(documento(linea("Dato: A.")), {"A": "[UN_SUSTITUTO_MUY_LARGO]"})
    assert informe["avisos"] == ["sustituto_pequeno"]


def test_barra_negra_sin_texto():
    salida, _i, e = procesar(documento(linea("Comparece Ana Ruiz hoy.")), {"Ana Ruiz": "█████"})
    assert "█" not in texto(salida) and "Ana" not in texto(salida)
    i = e.texto.index("Ana Ruiz")
    [zona] = e.zonas(i, i + 8)
    with pymupdf.open(stream=salida) as doc:
        r = pymupdf.Rect(zona.caja)
        pix = doc[0].get_pixmap(
            clip=pymupdf.Rect(r.x0 + 2, (r.y0 + r.y1) / 2 - 1, r.x1 - 2, (r.y0 + r.y1) / 2 + 1)
        )
        assert max(pix.samples) < 50  # negro


def test_dato_partido_en_dos_lineas():
    def pagina(p):
        p.insert_text((72, 100), "Lo firma Ana Fernán-")
        p.insert_text((72, 114), "dez Ruiz.")

    salida, _i, _e = procesar(documento(pagina), {"Ana Fernández Ruiz": "[PER]"})
    resto = texto(salida)
    assert "Fern" not in resto and "dez" not in resto and "Ruiz" not in resto and "-" not in resto
    assert resto.count("[PER]") == 1


@pytest.mark.parametrize("giro", [90, 180, 270])
def test_pagina_girada(giro):
    def pagina(p):
        p.insert_text((72, 100), "Comparece Ana Ruiz hoy.")
        p.set_rotation(giro)

    salida, _i, _e = procesar(documento(pagina), {"Ana Ruiz": "[PER]"})
    with pymupdf.open(stream=salida) as doc:
        assert doc[0].rotation == giro
        resto = doc[0].get_text()
        assert "Ana" not in resto and "[PER]" in resto and "Comparece" in resto
        # El sustituto va en la misma línea y con la misma orientación que el texto original.
        lineas = [linea for b in doc[0].get_text("dict")["blocks"] for linea in b.get("lines", ())]
        assert {tuple(round(v) for v in linea["dir"]) for linea in lineas} == {
            tuple(round(v) for v in lineas[0]["dir"])
        }


def test_texto_invisible_y_fuera_de_la_pagina():
    def pagina(p):
        p.insert_text((72, 100), "Texto normal.")
        p.insert_text((72, 200), "Oculto 12345678Z", render_mode=3)
        p.insert_text((72, 900), "Fuera 87654321X")

    salida, _i, _e = procesar(documento(pagina), {"12345678Z": "[DNI]", "87654321X": "[DNI]"})
    resto = texto(salida)
    assert "12345678Z" not in resto and "87654321X" not in resto
    assert "[DNI]" not in resto  # lo que no se ve no se sustituye: solo se elimina


# --- Elementos que la preparación convierte en contenido


def test_formulario():
    def pagina(p):
        p.insert_text((72, 80), "Solicitud")
        w = pymupdf.Widget()
        w.field_type, w.field_name, w.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, "nombre", "Luis Gómez"
        w.rect = pymupdf.Rect(72, 100, 272, 120)
        p.add_widget(w)

    salida, _i, _e = procesar(documento(pagina), {"Luis Gómez": "[PER]"})
    assert "Luis" not in texto(salida)
    with pymupdf.open(stream=salida) as doc:
        assert not list(doc[0].widgets())


def test_capa_oculta_sigue_oculta():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 80), "Texto visible.")
    capa = doc.add_ocg("Notas de Ana Ruiz", on=False)
    p.insert_text((72, 200), "Nota: Ana Ruiz", oc=capa)
    salida, _informe, _e = procesar(doc.tobytes(), {"Ana Ruiz": "[PER]"})
    resto = texto(salida)
    assert "Ana Ruiz" not in resto
    with pikepdf.open(io.BytesIO(salida)) as pdf:
        props = pdf.Root.OCProperties
        assert len(props.D.OFF) == 1
        assert str(props.OCGs[0].Name).startswith("Capa oculta")
    assert b"Notas de Ana" not in salida


def test_actualtext_no_esconde_el_texto():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 100), "Ana Ruiz")
    xref = p.get_contents()[0]
    flujo = doc.xref_stream(xref)
    doc.update_stream(xref, b"/Span <</ActualText (Otra cosa)>> BDC\n" + flujo + b"\nEMC")
    salida, _i, e = procesar(doc.tobytes(), {"Ana Ruiz": "[PER]"})
    assert "Ana Ruiz" in e.texto and "Otra cosa" not in e.texto
    assert "Ana" not in texto(salida)


# --- Imágenes


def escaneado(texto_="Comparece Ana Ruiz con DNI 12345678Z") -> bytes:
    o = pymupdf.open()
    p = o.new_page()
    p.insert_text((72, 100), texto_, fontsize=14)
    pix = p.get_pixmap(dpi=150)
    doc = pymupdf.open()
    q = doc.new_page()
    q.insert_image(q.rect, pixmap=pix)
    q.insert_text((72, 100), texto_, fontsize=14, render_mode=3)  # capa OCR previa
    return doc.tobytes()


def test_los_datos_de_una_imagen_se_borran_de_sus_pixeles():
    _info, preparado = preparar(escaneado())
    e = Extraido(extraer(preparado))
    # Simula lo leído por el OCR: la misma palabra, con origen «r».
    i = e.texto.index("12345678Z")
    caja = e.zonas(i, i + 9)[0].caja
    t = [{"zonas": [[0, *caja, "r"]], "sustituto": "[DNI]"}]
    informe, salida = tachar(preparado, tachaduras=t)
    assert informe["imagenes"] == 1
    with pymupdf.open(stream=salida) as doc:
        [xref] = [x[0] for x in doc[0].get_images()]
        pix = pymupdf.Pixmap(doc, xref)
        img = np.asarray(Image.frombytes("RGB" if pix.n >= 3 else "L", (pix.width, pix.height), pix.samples))
        escala = pix.width / doc[0].rect.width
        x0, y0, x1, y1 = (round(v * escala) for v in caja)
        assert img[y0 + 2 : y1 - 2, x0 + 2 : x1 - 2].max() < 30  # negro en la propia imagen
        # La capa OCR previa también pierde el dato, aunque no se haya detectado ahí.
        assert "12345678Z" not in doc[0].get_text() and "Comparece" in doc[0].get_text()
        assert "[DNI]" in doc[0].get_text()


# --- Otros


def test_en_el_proceso_aislado():
    datos = documento(linea("Comparece Ana Ruiz hoy."))
    _info, preparado = ejecutar("motor.redaccion:preparar", datos, memoria_mb=1024, segundos=30)
    e = Extraido(ejecutar("motor.extraccion:extraer", preparado, memoria_mb=1024, segundos=30))
    i = e.texto.index("Ana Ruiz")
    t = tachaduras(e, [Hallazgo(i, i + 8, "PERSONA", "Ana Ruiz", 1.0, "prueba")], ["[PER]"])
    informe, salida = ejecutar(
        "motor.redaccion:tachar", preparado, memoria_mb=1024, segundos=30, tachaduras=t
    )
    assert "Ana" not in texto(salida) and informe["zonas"] == 1


def test_un_dato_sin_posicion_es_un_error():
    e = Extraido(
        {
            "texto": "a\n\nb",
            "posiciones": [[0, 0, 0, 1, 1, "t", 1], None, None, [0, 0, 2, 1, 3, "t", 2]],
            "paginas": [{}],
        }
    )
    with pytest.raises(ValueError):
        tachaduras(e, [Hallazgo(1, 3, "X", "", 1.0, "prueba")], ["[X]"])
