"""Hojas de cálculo Excel (#43): preparación, fórmulas, celdas, nombres de hoja, tablas y corpus trampa de extremo a
extremo."""

import io
import re

import pytest
from ayuda_ldap import entrar
from ayuda_ooxml import (
    CORREO,
    DNI,
    ESTILO_FECHA,
    NOMBRE,
    RESTOS,
    cambiar,
    fila,
    hoja,
    partes_de,
    texto_x,
    trampa_xlsx,
    xlsx,
)
from django.core.files.uploadedfile import SimpleUploadedFile
from lxml import etree
from PIL import Image

from motor import excel
from motor.deteccion import Deteccion
from motor.formatos import reconocer
from motor.llm import Uso
from motor.ocr import Tesseract
from trabajos import modelo
from trabajos.models import Contenido, Trabajo
from trabajos.tareas import procesar

INFOTIPOS = ["PERSONA", "DNI", "EMAIL", "TELEFONO"]
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


@pytest.fixture
def cola(monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        return [
            Deteccion(m.start(), m.end(), "PERSONA", origen="llm")
            for m in re.finditer(r"Ana Ruiz|Juan Pérez Gil", texto)
        ], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    return enviados


def restos(datos: bytes) -> list[str]:
    encontrados = []
    for nombre, contenido in partes_de(datos).items():
        for resto in RESTOS:
            for codificado in (resto.encode(), resto.encode("utf-16-le"), resto.lower().encode()):
                if codificado in contenido or codificado in contenido.lower():
                    encontrados.append(f"{nombre}: {resto}")
    return encontrados


def celdas(datos: bytes, parte: str = "xl/worksheets/sheet1.xml") -> dict[str, etree._Element]:
    arbol = etree.fromstring(partes_de(datos)[parte])
    return {c.get("r"): c for c in arbol.iter(f"{X}c")}


def sustituir(datos: bytes, buscado: str, sustituto: str) -> tuple[dict, bytes]:
    """Prepara el libro y sustituye cada aparición de `buscado` en su texto."""
    _info, preparado = excel.preparar(datos)
    texto = excel.leer(preparado)["texto"]
    tramos = [[m.start(), m.end(), sustituto] for m in re.finditer(re.escape(buscado), texto)]
    return excel.escribir(preparado, tramos=tramos, imagenes={})


def test_se_reconoce_por_el_contenido():
    assert reconocer(trampa_xlsx(), "x.zip") == "xlsx"
    assert reconocer(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "cifrado.xlsx") == "xlsx"
    binario = cambiar(
        trampa_xlsx(),
        "[Content_Types].xml",
        lambda x: x.replace(b"spreadsheetml.sheet.main+xml", b"ms-excel.sheet.binary.macroEnabled.main"),
    )
    assert reconocer(binario, "libro.xlsb") is None


def test_preparar_quita_lo_que_guarda_copias_de_los_datos():
    info, preparado = excel.preparar(trampa_xlsx())
    assert info["avisos"] == [
        "comentarios",
        "conexiones",
        "filas_ocultas",
        "formulas",
        "hojas_ocultas",
        "nombres",
        "tablas_dinamicas",
        "vinculos_externos",
    ]
    partes = partes_de(preparado)
    assert sorted(n for n in partes if not n.endswith(".rels")) == [
        "[Content_Types].xml",
        "xl/charts/chart1.xml",
        "xl/drawings/drawing1.xml",
        "xl/media/image1.png",
        "xl/styles.xml",
        "xl/tables/table1.xml",
        "xl/workbook.xml",
        "xl/worksheets/sheet1.xml",
    ]
    hoja_ = partes["xl/worksheets/sheet1.xml"]
    for quitado in (
        b"<f>",
        b"<f ",
        b"formula1",
        b"cfRule",
        b"hyperlink",
        b"filterColumn",
        b"rPh",
        b'hidden="1"',
    ):
        assert quitado not in hoja_
    libro = partes["xl/workbook.xml"]
    assert b"aruiz" not in libro and b"definedName" not in libro and b"Oculta" not in libro
    assert b'name="Tabla1"' in partes["xl/tables/table1.xml"]
    assert b"<c:f>" not in partes["xl/charts/chart1.xml"] and b"strLit" in partes["xl/charts/chart1.xml"]
    assert excel.textos(preparado)["problemas"] == []


def test_lectura_con_cabeceras_fechas_y_formulas():
    _info, preparado = excel.preparar(trampa_xlsx())
    leido = excel.leer(preparado)
    texto = leido["texto"]
    assert texto.startswith(f"Hoja: Expediente {NOMBRE}\nNombre | DNI | Correo")
    # Cada valor, con la cabecera de su columna; las fórmulas, con su resultado; la fecha, como se ve.
    assert (
        f"Nombre: {NOMBRE} | DNI: {DNI} | Correo: {CORREO} | Teléfono: 612345678 | Alta: 15/03/1980" in texto
    )
    assert f"Copia: {NOMBRE} | Letras: 8" in texto
    assert "Nombre: Juan Pérez Gil" in texto  # un texto con formato, de varios fragmentos
    assert f"Antes: {NOMBRE}" in texto  # la fila oculta se muestra y se lee
    for otro in (
        f"Expediente de {NOMBRE}",
        f"Responsable: {NOMBRE}",
        f"Foto de {NOMBRE}",
        f"Pagos a {NOMBRE}",
    ):
        assert otro in texto  # encabezado, forma, texto alternativo y gráfico
    assert "Oculta" not in texto and "Revisar el DNI" not in texto
    assert leido["imagenes"] == ["xl/media/image1.png"]


def test_una_celda_numerica_sustituida_pasa_a_ser_texto():
    datos = xlsx(
        [("Datos", hoja(fila(1, texto_x("A1", "Teléfono")) + fila(2, '<c r="A2"><v>612345678</v></c>')), [])]
    )
    info, resultado = sustituir(datos, "612345678", "[TEL]")
    c = celdas(resultado)["A2"]
    assert c.get("t") == "inlineStr" and c.findtext(f"{X}is/{X}t") == "[TEL]" and c.find(f"{X}v") is None
    assert info == {"avisos": []}


def test_fechas_en_formato_propio_y_de_1904():
    estilos = (
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="dd&quot; de &quot;mmmm&quot; de &quot;yyyy hh:mm"/>'
        '</numFmts><cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/></cellXfs>'
    )
    filas = fila(1, '<c r="A1" s="1"><v>29295</v></c>', '<c r="B1" s="2"><v>29295.5</v></c>',
                 '<c r="C1"><v>12.0</v></c>', '<c r="D1" t="b"><v>1</v></c>')  # fmt: skip
    assert (
        "15/03/1980 | 15/03/1980 12:00 | 12\n"
        in excel.leer(xlsx([("Datos", hoja(filas), [])], estilos=estilos))["texto"]
    )
    de_1904 = xlsx([("Datos", hoja(fila(1, '<c r="A1" s="1"><v>0.5</v></c>')), [])],
                   libro='<workbookPr date1904="1"/>', estilos=ESTILO_FECHA)  # fmt: skip
    assert "01/01/1904" in excel.leer(de_1904)["texto"]


def test_formulas_sustituidas_se_avisan_y_no_dejan_marca():
    filas = fila(1, texto_x("A1", NOMBRE), f'<c r="B1" t="str"><f>A1</f><v>{NOMBRE}</v></c>',
                 '<c r="C1"><f>1+1</f><v>2</v></c>')  # fmt: skip
    info, resultado = sustituir(xlsx([("Datos", hoja(filas), [])]), NOMBRE, "[PER]")
    assert info == {"avisos": ["formulas_sustituidas"]}
    c = celdas(resultado)
    assert c["B1"].findtext(f"{X}is/{X}t") == "[PER]" and c["C1"].findtext(f"{X}v") == "2"
    assert b"anonimizador" not in partes_de(resultado)["xl/worksheets/sheet1.xml"]
    # Sin sustituir nada en una fórmula, no hay aviso.
    info, _resultado = sustituir(xlsx([("Datos", hoja(filas), [])]), "Nada", "[PER]")
    assert info == {"avisos": []}


def test_nombres_de_hoja_validos_y_distintos():
    datos = xlsx(
        [
            (f"Caso {NOMBRE}", hoja(fila(1, texto_x("A1", "x"))), []),
            (f"Otro {NOMBRE}", hoja(fila(1, texto_x("A1", "y"))), []),
            ("Caso [PER]", hoja(fila(1, texto_x("A1", "z"))), []),
        ]
    )
    _info, resultado = sustituir(datos, NOMBRE, "[PER]")
    libro = etree.fromstring(partes_de(resultado)["xl/workbook.xml"])
    assert [h.get("name") for h in libro.iter(f"{X}sheet")] == ["Caso (PER)", "Otro (PER)", "Caso (PER) (2)"]


def test_las_columnas_de_una_tabla_siguen_a_su_cabecera():
    tabla = (
        '<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="3" name="T" displayName="T" '
        'ref="B2:C3"><tableColumns count="2"><tableColumn id="1" name="Ana Ruiz"/>'
        '<tableColumn id="2" name="Ana Ruiz 2"/></tableColumns></table>'
    )
    filas = fila(2, texto_x("B2", NOMBRE), texto_x("C2", f"{NOMBRE} 2")) + fila(3, texto_x("B3", "1"))
    datos = xlsx(
        [("Datos", hoja(filas, '<tableParts count="1"><tablePart r:id="rIdT"/></tableParts>'),
          [("rIdT", "table", "../tables/table1.xml")])],
        partes={"xl/tables/table1.xml": tabla},
        tipos=[("xl/tables/table1.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml")],
    )  # fmt: skip
    _info, resultado = sustituir(datos, NOMBRE, "[PER]")
    columnas = etree.fromstring(partes_de(resultado)["xl/tables/table1.xml"]).iter(f"{X}tableColumn")
    assert [c.get("name") for c in columnas] == ["[PER]", "[PER] 2"]
    _info, resultado = sustituir(datos, f"{NOMBRE} 2", NOMBRE)  # dos cabeceras iguales: Excel no lo admite
    columnas = etree.fromstring(partes_de(resultado)["xl/tables/table1.xml"]).iter(f"{X}tableColumn")
    assert [c.get("name") for c in columnas] == [NOMBRE, f"{NOMBRE} (2)"]
    assert celdas(resultado)["C2"].findtext(f"{X}is/{X}t") == f"{NOMBRE} (2)"


def test_rechazos():
    datos = xlsx([("Datos", hoja(fila(1, texto_x("A1", "Hola"))), [])])
    con_macros = cambiar(
        datos,
        "[Content_Types].xml",
        lambda x: x.replace(b"spreadsheetml.sheet.main+xml", b"ms-excel.sheet.macroEnabled.main+xml"),
    )
    assert excel.analizar(con_macros) == {"problema": "macros"}
    assert excel.analizar(datos) == {"paginas": 1}
    # Sin celdas también se trata: el nombre de la hoja puede contener datos.
    assert excel.analizar(xlsx([(NOMBRE, hoja(""), [])])) == {"paginas": 1}
    solo_oculta = xlsx([("Datos:hidden", hoja(fila(1, texto_x("A1", "Hola"))), [])])
    assert excel.analizar(solo_oculta) == {"problema": "danado"}
    roto = xlsx([("Datos", hoja(fila(1, '<c r="A1" t="s"><v>7</v></c>')), [])], compartidos=["<t>a</t>"])
    assert excel.analizar(roto) == {"problema": "danado"}


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_corpus_trampa(client, cola):
    entrar(client, "usuario")
    r = client.post("/documento/", {"ficheros": SimpleUploadedFile("libro.xlsx", trampa_xlsx())})
    assert r.status_code == 302, r.content.decode()
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": INFOTIPOS})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    procesar(cola.pop())
    d = t.documentos.get()
    assert d.estado == "terminado", d.error
    resultado = d.abrir(Contenido.Tipo.RESULTADO)
    assert restos(resultado) == []
    assert {"formulas", "formulas_sustituidas", "hojas_ocultas", "tablas_dinamicas"} <= set(d.avisos)
    texto = excel.leer(resultado)["texto"]
    assert texto.startswith("Hoja: Expediente (PER)\n")
    assert "Nombre: [PER] | DNI: [DNI] | Correo: [EMAIL] | Teléfono: [TEL] | Alta: 15/03/1980" in texto
    assert "Copia: [PER] | Letras: 8" in texto and "Pagos a [PER]" in texto
    c = celdas(resultado)
    assert c["D2"].get("t") == "inlineStr" and c["E2"].findtext(f"{X}v") == "29295"
    imagen = partes_de(resultado)["xl/media/image1.png"]
    leido = " ".join(
        x.texto for x in Tesseract().leer(Image.open(io.BytesIO(imagen)).convert("RGB"), ("spa",))
    )
    assert "Ruiz" not in leido
    r = client.get(f"/trabajos/{t.pk}/documentos/1/")
    assert r["Content-Type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert r["Content-Disposition"].endswith('.xlsx"')
    for nombre, contenido in partes_de(resultado).items():
        if nombre.endswith((".xml", ".rels")):
            assert b"anonimizador" not in contenido
            etree.fromstring(contenido)
    assert NOMBRE not in str(d.resumen) and DNI not in str(d.avisos)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("ldap_de_prueba")
def test_en_un_lote(client, cola):
    entrar(client, "usuario")
    libro = xlsx([("Datos", hoja(fila(1, texto_x("A1", "Nombre")) + fila(2, texto_x("A2", NOMBRE))), [])])
    r = client.post("/lote/", {"ficheros": [SimpleUploadedFile(f"l{i}.xlsx", libro) for i in range(2)]})
    assert r.status_code == 302, r.content.decode()
    base = r["Location"].removesuffix("modo/")
    client.post(f"{base}modo/", {"modo": "anonimizar:tokenizar"})
    r = client.post(f"{base}datos/", {"infotipos": ["PERSONA"]})
    t = Trabajo.objects.get(pk=r["Location"].split("/")[2])
    while cola:
        procesar(cola.pop(0))
    for d in t.documentos.all():
        assert d.estado == "terminado", d.error
        assert "Nombre: [PER]" in excel.leer(d.abrir(Contenido.Tipo.RESULTADO))["texto"]
