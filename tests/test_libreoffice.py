"""Los resultados de Office, abiertos en una aplicación real (#98). Se omiten si LibreOffice no está instalado.

LibreOffice es más tolerante que Microsoft Office: que abra un resultado no garantiza que Office no pida
repararlo. Pero detecta un paquete roto y permite comparar lo que se ve con lo que se espera, también con
documentos creados por una aplicación real y no escritos a mano.
"""

import csv
import io
import os
import re

import pymupdf
import pytest
from ayuda_libreoffice import SOFFICE, convertir, hoja_odf, preparar_perfil, presentacion_odf, texto_odf
from ayuda_ooxml import CORREO, DNI, NOMBRE, RESTOS, trampa, trampa_pptx, trampa_xlsx

from motor import excel, powerpoint, word

# En la integración continua deben ejecutarse: allí falta LibreOffice solo si falla su instalación.
pytestmark = pytest.mark.skipif(
    not SOFFICE and not os.environ.get("REQUIERE_LIBREOFFICE"), reason="LibreOffice no está instalado"
)
MODULOS = {"docx": word, "pptx": powerpoint, "xlsx": excel}
SUSTITUCIONES = ((NOMBRE, "[PER]"), ("Juan Pérez Gil", "[PER]"), (DNI, "[DNI]"), (CORREO, "[EMAIL]"))


@pytest.fixture(scope="module")
def libreoffice(tmp_path_factory):
    """`convertir(ficheros, formato)`, con un perfil propio: no toca el de quien ejecuta las pruebas."""
    perfil = preparar_perfil(tmp_path_factory.mktemp("perfil-libreoffice"))
    return lambda ficheros, formato: convertir(
        perfil, tmp_path_factory.mktemp("conversion"), ficheros, formato
    )


def tratar(formato: str, datos: bytes) -> tuple[list, list, bytes]:
    """Prepara, sustituye los datos de prueba y verifica, como el proceso de un documento. Devuelve los avisos de
    preparar y de escribir, y el resultado."""
    modulo = MODULOS[formato]
    info, preparado = modulo.preparar(datos)
    texto = modulo.leer(preparado)["texto"]
    tramos = [[m.start(), m.end(), s] for v, s in SUSTITUCIONES for m in re.finditer(re.escape(v), texto)]
    escrito, resultado = modulo.escribir(preparado, tramos=tramos, imagenes={})
    restos = modulo.textos(resultado)
    assert restos["problemas"] == []
    assert not [(lugar, v) for lugar, t in restos["lugares"] for v, _s in SUSTITUCIONES if v in t]
    return info["avisos"], escrito["avisos"], resultado


def texto_pdf(datos: bytes) -> str:
    with pymupdf.open(stream=datos, filetype="pdf") as d:
        return " ".join(" ".join(p.get_text().split()) for p in d)


def sin_restos(texto: str) -> list[str]:
    return [r for r in RESTOS if r.lower() in texto.lower()]


def filas_csv(datos: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(datos.decode("utf-8-sig"))))


def test_los_resultados_de_los_corpus_trampa_se_abren(libreoffice):
    resultados = {f"trampa.{f}": tratar(f, d)[2] for f, d in (("docx", trampa()), ("pptx", trampa_pptx()),
                                                                ("xlsx", trampa_xlsx()))}  # fmt: skip
    pdfs = libreoffice(resultados, "pdf")
    assert set(pdfs) == set(resultados), "LibreOffice no ha podido abrir algún resultado"
    esperado = {
        "trampa.docx": [
            "Expediente de [PER]",
            "D. [PER], con DNI [DNI].",
            "Contacto: [EMAIL]",
            "Interesada [PER]",
        ],
        "trampa.pptx": ["Preparado por [PER]", "D. [PER], DNI [DNI]", "Contacto: [EMAIL]", "Pagos a [PER]"],
        "trampa.xlsx": ["Expediente de [PER]", "Antes: [PER]", "Responsable: [PER]", "Pagos a [PER]"],
    }
    for nombre, pdf in pdfs.items():
        texto = texto_pdf(pdf)
        assert sin_restos(texto) == [], nombre
        for fragmento in esperado[nombre]:
            assert fragmento in texto, (nombre, fragmento, texto)
    # Las celdas, como las ve LibreOffice: fórmulas con su resultado, la fecha y el número, como eran.
    assert filas_csv(libreoffice({"trampa.xlsx": resultados["trampa.xlsx"]}, "csv")["trampa.xlsx"]) == [
        ["Nombre", "DNI", "Correo", "Teléfono", "Alta", "Copia", "Letras"],
        ["[PER]", "[DNI]", "[EMAIL]", "612345678", "15/03/1980", "[PER]", "8"],
        ["[PER]", "Sin DNI", "", "", "", "", ""],
        ["Antes: [PER]", "", "", "", "", "", ""],
    ]


def test_documentos_creados_por_libreoffice(libreoffice):
    originales = {}
    for nombre, odf, formato in (
        ("texto.fodt", texto_odf(), "docx"),
        ("hoja.fods", hoja_odf(), "xlsx"),
        ("presentacion.fodp", presentacion_odf(), "pptx"),
    ):
        originales[f"original.{formato}"] = libreoffice({nombre: odf}, formato)[nombre]
    avisos, resultados = {}, {}
    for nombre, datos in originales.items():
        formato = nombre.rsplit(".", 1)[1]
        avisos[formato], escritos, resultados[nombre] = tratar(formato, datos)
        avisos[formato] += escritos
    assert avisos == {
        "docx": ["cambios", "comentarios"],
        "xlsx": [
            "comentarios",
            "filas_ocultas",
            "formulas",
            "hojas_ocultas",
            "nombres",
            "formulas_sustituidas",
        ],
        "pptx": ["diapositivas_ocultas"],
    }
    pdfs = libreoffice(resultados, "pdf")
    assert set(pdfs) == set(resultados), "LibreOffice no ha podido abrir algún resultado"
    texto = {n.rsplit(".", 1)[1]: texto_pdf(p) for n, p in pdfs.items()}
    assert all(sin_restos(t) == [] for t in texto.values()), texto
    assert (
        "Expediente de [PER] D. [PER], con DNI [DNI]. Contacto: [EMAIL] Interesada [PER] Firma: [PER]."
        in (texto["docx"])
    )
    assert "Borrado" not in texto["docx"] and "Revisar" not in texto["docx"]
    assert texto["pptx"] == "D. [PER], DNI [DNI] Contacto: [EMAIL]"  # sin la diapositiva oculta
    assert texto["xlsx"].startswith("Expediente (PER)")  # el encabezado muestra el nombre de la hoja
    assert filas_csv(libreoffice({"r.xlsx": resultados["original.xlsx"]}, "csv")["r.xlsx"]) == [
        ["Nombre", "DNI", "Teléfono", "Alta", "Copia"],
        ["[PER]", "[DNI]", "612345678", "15/03/1980", "[PER] ([DNI])"],
        ["Antes: [PER]", "", "", "", ""],
    ]
