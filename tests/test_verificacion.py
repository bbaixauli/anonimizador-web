import json
import re
from types import SimpleNamespace

import pymupdf
import pytest

from motor.analisis import Hallazgo
from motor.sustitucion import Transformado
from motor.verificacion import comprobar, contenido
from trabajos import proceso, restantes, verificacion
from trabajos.errores import ErrorProceso

VALORES = ["Ana Ruiz Gómez", "12345678Z"]


def lugares(**kw):
    return list(kw.items())


# --- Comprobación


def test_encuentra_las_variantes_de_formato():
    for texto in ("ANA RUIZ GOMEZ", "ana  ruiz-gómez", "DNI 12.345.678-Z", "dni 12345678 z"):
        assert comprobar(lugares(texto=texto), VALORES), texto


def test_las_erratas_solo_en_lo_leido_con_ocr():
    assert comprobar(lugares(texto="Ana Ruiz Gomes"), VALORES) == []
    assert comprobar(lugares(páginas="Ana Ruiz Gomes"), VALORES) == [{"lugar": "páginas", "valor": 0}]
    assert comprobar(lugares(imágenes="DNl 12345678Z"), VALORES) == [{"lugar": "imágenes", "valor": 1}]


def test_con_erratas_tampoco_confunde_partes_de_palabras_ni_de_numeros():
    pagina = "Expediente 2024/004817. Firmado: Anabela Ruizgomez."
    assert comprobar(lugares(páginas=pagina), ["2024004", "Ana Ruiz Gómez"]) == []
    assert comprobar(lugares(páginas="Expediente 2024/0048I7."), ["2024/004817"]) != []


def test_no_confunde_partes_de_palabras():
    assert comprobar(lugares(texto="Anabel Ruizgómez y 9123456789Z0"), VALORES) == []


def test_los_sustitutos_no_provocan_falsos_fallos():
    # Un seudónimo puede contener por azar el valor original o parecerse a él.
    texto = "Firma Ana Ruiz Gómez-Prado, con DNI 12345678Z0."
    assert comprobar(lugares(texto=texto), VALORES)
    assert comprobar(lugares(texto=texto), VALORES, sustitutos=["Ana Ruiz Gómez-Prado", "12345678Z0"]) == []


def test_repite_las_reglas_en_el_texto_de_las_paginas():
    def detectar(texto):
        return [(i, i + 9, "DNI") for i in range(len(texto)) if texto[i : i + 9] == "87654321X"]

    fugas = comprobar(lugares(texto="DNI 87654321X", páginas="DNI 87654321X"), VALORES, detectar=detectar)
    assert fugas == [{"lugar": "texto", "infotipo": "DNI"}]  # en lo leído con OCR daría falsos fallos


def test_el_informe_no_contiene_valores():
    fugas = comprobar(lugares(texto="Ana Ruiz Gómez, 12345678Z", estructura="12345678Z"), VALORES)
    assert len(fugas) == 3
    assert not any(v in json.dumps(fugas, ensure_ascii=False) for v in ("Ana", "12345678"))


# --- Contenido del PDF


def pdf(dibujar) -> bytes:
    doc = pymupdf.open()
    dibujar(doc, doc.new_page())
    return doc.tobytes()


def fugas_en(datos):
    return {f["lugar"] for f in comprobar(contenido(datos)["lugares"], VALORES)}


def test_mira_en_todos_los_elementos():
    def metadatos(doc, p):
        p.insert_text((72, 72), "Resolución")
        doc.set_metadata({"author": "Ana Ruiz Gómez"})

    def invisible(doc, p):
        p.insert_text((72, 72), "DNI 12345678Z", render_mode=3)

    def fuera(doc, p):
        p.insert_text((72, -50), "Ana Ruiz Gómez")

    def imagen(doc, p):
        o = pymupdf.open()
        q = o.new_page(width=400, height=100)
        q.insert_text((10, 50), "DNI 12345678Z", fontsize=24)
        p.insert_image(pymupdf.Rect(72, 72, 472, 172), pixmap=q.get_pixmap(dpi=150))

    assert "estructura" in fugas_en(pdf(metadatos))
    assert "texto" in fugas_en(pdf(invisible))
    assert "texto" in fugas_en(pdf(fuera))
    assert {"imágenes", "páginas"} <= fugas_en(pdf(imagen))


def test_documento_limpio():
    def limpio(doc, p):
        p.insert_text((72, 72), "Comparece [PERSONA] con DNI [DNI].")

    assert fugas_en(pdf(limpio)) == set()


# --- En el trabajo


def trabajo():
    return SimpleNamespace(
        configuracion={"proceso": {"memoria": 1024, "tiempo": 120}, "lectura": {"idiomas": ["spa"]}}
    )


def test_verificar_pdf(monkeypatch):
    monkeypatch.setattr(verificacion, "reglas_del_trabajo", lambda t, descartados=(): lambda texto: [])

    def dibujar(texto):
        return lambda doc, p: p.insert_text((72, 72), texto)

    informe = verificacion.verificar_pdf(pdf(dibujar("Comparece [P].")), VALORES, ["[P]"], trabajo())
    assert informe["fugas"] == 0 and "texto" in informe["lugares"]
    with pytest.raises(ErrorProceso) as e:
        verificacion.verificar_pdf(pdf(dibujar("Comparece Ana Ruiz Gómez.")), VALORES, [], trabajo())
    assert e.value.codigo == "verificacion_fallo"


def test_verificar_texto(monkeypatch):
    monkeypatch.setattr(proceso, "reglas_del_trabajo", lambda t, descartados=(): lambda texto: [])
    original = "Ana Ruiz Gómez y otra vez Ana Ruiz Gómez"
    hallazgos = [Hallazgo(0, 14, "PERSONA", "e1"), Hallazgo(26, 40, "PERSONA", "e1")]
    bien = Transformado("[P] y otra vez [P]", [(0, 3, "PERSONA"), (15, 18, "PERSONA")], ["[P]", "[P]"])
    proceso.verificar_texto(original, hallazgos, bien, None)
    mal = Transformado("[P] y otra vez Ana Ruiz Gómez", [(0, 3, "PERSONA")], ["[P]"])
    with pytest.raises(ErrorProceso):
        proceso.verificar_texto(original, hallazgos[:1], mal, None)


def test_con_aviso_se_anotan_los_datos_que_quedan_y_donde(monkeypatch, caplog):
    monkeypatch.setattr(verificacion, "reglas_del_trabajo", lambda t, descartados=(): lambda texto: [])
    doc = pdf(lambda d, p: p.insert_text((72, 72), "Comparece Ana Ruiz Gómez."))
    quedan = restantes.empezar()
    try:
        informe = verificacion.verificar_pdf(doc, VALORES, [], trabajo(), tipos={VALORES[0]: "PERSONA"})
        verificacion.verificar_pdf(doc, VALORES, [], trabajo(), tipos={VALORES[0]: "PERSONA"})
    finally:
        restantes.terminar()
    assert informe["fugas"] >= 1
    assert restantes.lista(quedan) == [
        {"dato": "Ana Ruiz Gómez", "infotipo": "PERSONA", "lugares": ["flujos", "texto"]}
    ]
    assert "Ana" not in caplog.text and "'infotipo': 'PERSONA', 'longitud': 14" in caplog.text


def test_si_la_configuracion_lo_bloquea_no_se_entrega(monkeypatch):
    monkeypatch.setattr(verificacion, "reglas_del_trabajo", lambda t, descartados=(): lambda texto: [])
    t = trabajo()
    t.configuracion["proceso"]["verificacion"] = "bloquear"
    restantes.empezar()
    try:
        with pytest.raises(ErrorProceso):
            verificacion.verificar_pdf(
                pdf(lambda d, p: p.insert_text((72, 72), "Ana Ruiz Gómez")), VALORES, [], t
            )
    finally:
        restantes.terminar()


def test_lo_que_encuentran_las_reglas_lleva_el_dato_solo_si_se_pide():
    def detectar(texto):
        return [(m.start(), m.end(), "DNI") for m in re.finditer(r"\d{8}[A-Z]", texto)]

    assert comprobar(lugares(texto="DNI 87654321X"), [], detectar=detectar) == [
        {"lugar": "texto", "infotipo": "DNI"}
    ]
    assert comprobar(lugares(texto="DNI 87654321X"), [], detectar=detectar, datos=True) == [
        {"lugar": "texto", "infotipo": "DNI", "dato": "87654321X"}
    ]
