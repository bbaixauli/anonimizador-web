"""Cada infotipo con formato conocido: variantes que se deben detectar y textos parecidos que no."""

import time

import pytest

from motor import reglas
from motor.infotipos import CONTEXTUALES, INFOTIPOS

# Entre corchetes, el dato; sin ellos, todo el texto lo es.
CASOS = {
    "EMAIL": (
        ["ana.ruiz+x@example.com", "A_B@sub.example.org", "ñandú@example.es", "a" * 80 + "@example.com"],
        ["usuario@", "@usuario", "a @ b.es", "arroba@local"],
    ),
    "TELEFONO": (
        ["Tel. [600 000 123]", "móvil [600000123]", "llame al [910-000-123]", "+34 600 00 01 23", "0034600000123"],
        ["importe 600 000 123", "lote 600000123", "Tel. 12"],
    ),
    "CODIGO_POSTAL": (["[28013] Madrid", "C.P. [08001]", "código postal: [46001]"], ["28013 euros", "60001 Roma"]),
    "DNI": (
        ["12345678Z", "12.345.678-Z", "12345678 z", "12345678‑Z", "12345678 Z", "1234567L"],
        ["12345678A", "112345678Z", "12345678"],
    ),
    "NIE": (["X1234567L", "x-1234567-l", "X 1.234.567 L"], ["X1234567A", "K1234567L"]),
    "CIF": (["A58818501", "A-58818501", "A58.818.50-1", "P2807900B"], ["A58818502", "I58818501"]),
    "PASAPORTE": (["pasaporte n.º [AAA123456]"], ["referencia AAA123456"]),
    "NSS": (
        ["281234567840", "28/12345678/40", "28 12345678 40", "28.12345678.40"],
        ["281234567841", "28123456784"],
    ),
    "IBAN": (
        [
            "ES9121000418450200051332",
            "ES91 2100 0418 4502 0005 1332",
            "es91-2100-0418-4502-0005-1332",
            "ES91.2100.0418.4502.0005.1332",
            "ES91 2100 0418\n4502 0005 1332",
            "ES91 2100 0418 4502 0005 1332",
        ],
        ["ES9221000418450200051332", "ES91 2100 0418", "ES00 0000 0000 0000 0000 0000"],
    ),
    "CCC": (
        ["21000418450200051332", "2100 0418 45 0200051332", "2100-0418-45-0200051332"],
        ["21000418460200051332"],
    ),
    "TARJETA": (
        ["4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111", "378282246310005"],
        ["4111111111111112", "0000000000000000", "411111111111"],
    ),
    "URL": (
        ["https://example.org/a?b=1", "www.example.org", "tramites.example.org", "HTTP://EXAMPLE.ORG".lower()],
        ["fichero.pdf", "S.L."],
    ),
    "CSV": (
        ["CSV: [ABCD-1234-EF56-7890]", "código seguro de verificación [A1B2C3D4E5F6A7B8C9D0]"],
        ["pieza ABCD-1234-EF56-7890"],
    ),
    "FECHA": (
        [
            "01/02/2024",
            "1-2-2024",
            "01.02.2024",
            "01/02/24",
            "2024-02-01",
            "2024-02-01T10:20:30",
            "1 de febrero de 2024",
            "1 DE FEBRERO DE 2024",
            "1 febrero 2024",
            "1 de febrero de 2024",
            "3 d’abril de 2024",
            "3 de març del 2024",
            "3 de xaneiro de 2024",
        ],
        ["40/02/2024", "01/13/2024", "febrero de 2024", "expediente 12/345", "1/2"],
    ),
    "FECHA_NACIMIENTO": (["nacida el [01/02/1980]", "Fecha de nacimiento: [1 de marzo de 1980]"], ["el 01/02/1980"]),
    "EXPEDIENTE": (["EXP/2024/000123", "EXP-2024-123"], ["EXP/24/1"]),
    "EMPLEADO": (["EMP-00123"], ["EMP-123"]),
    "HISTORIA_CLINICA": (["NHC 12345678"], ["NHC 123"]),
    "MATRICULA": (["1234 BCD", "1234-BCD"], ["1234 ABC"]),
}  # fmt: skip
POSITIVOS = [(i, t) for i, (si, _) in CASOS.items() for t in si]
NEGATIVOS = [(i, t) for i, (_, no) in CASOS.items() for t in no]


@pytest.mark.parametrize(("infotipo", "texto"), POSITIVOS)
def test_se_detecta(infotipo, texto):
    esperado = texto[texto.index("[") + 1 : texto.index("]")] if "[" in texto else texto
    frase = f"Consta que {texto.replace('[', '').replace(']', '')}, según lo indicado."
    assert esperado in [frase[d.inicio : d.fin] for d in reglas.detectar(frase) if d.infotipo == infotipo]


@pytest.mark.parametrize(("infotipo", "texto"), NEGATIVOS)
def test_no_se_detecta(infotipo, texto):
    assert infotipo not in {d.infotipo for d in reglas.detectar(f"Consta que {texto}, según lo indicado.")}


def test_hay_casos_de_todos_los_infotipos_con_formato():
    assert set(CASOS) == set(INFOTIPOS) - set(CONTEXTUALES) | {"FECHA", "FECHA_NACIMIENTO"}


@pytest.mark.parametrize(
    ("infotipo", "texto"),
    [
        ("DNI", "DNI 12345678A"),
        ("NIE", "NIE X1234567A"),
        ("CIF", "CIF A58818502"),
        ("NSS", "afiliación 281234567841"),
        ("IBAN", "IBAN ES9221000418450200051332"),
        ("CCC", "cuenta 21000418460200051332"),
        ("TARJETA", "tarjeta 4111111111111112"),
    ],
)
def test_un_control_erroneo_se_detecta_por_el_contexto_con_menos_confianza(infotipo, texto):
    assert [d.confianza for d in reglas.detectar(texto) if d.infotipo == infotipo] == [reglas.BAJA]
    assert infotipo not in {d.infotipo for d in reglas.detectar(texto, umbral=0.6)}


def test_limitar_los_infotipos_no_cambia_el_tipo_de_los_datos():
    texto = "ES9121000418450200051332 y 12345678Z"
    assert [d.infotipo for d in reglas.detectar(texto, infotipos={"DNI"})] == ["DNI"]
    assert reglas.detectar(texto, infotipos={"CCC", "TARJETA"}) == []


N = 60_000


@pytest.mark.parametrize(
    "unidad",
    [
        "A", "a", "1", " ", ".", "-", "1 ", "1-", "a-", "A-", "a.", "a@", "x@a.", "www.", "http://", "Ana ", "Aa de ",
        "D. Ana ", "D. Ana de la ", "Calle ", "Calle de la ", "Calle Ana ", "S.L. ", "Ana, ", "C.P. ", "1/1/", "ES91",
        "ana@example.com ", "12345678Z ", "EXP/", "Abcd-", "é", "­", "1 de ", "DNI ",
    ],
)  # fmt: skip
def test_un_texto_preparado_no_bloquea_el_proceso(unidad):
    """Con repeticiones sin límite, 100.000 letras seguidas tardaban más de dos minutos."""
    t0 = time.perf_counter()
    reglas.detectar(unidad * (N // len(unidad)))
    reglas.detectar("D. Ana" + unidad * (N // len(unidad)) + "!")
    assert time.perf_counter() - t0 < 5
