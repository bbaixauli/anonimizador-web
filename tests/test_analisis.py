import itertools
import random
import time

import pytest

from motor import reglas
from motor.analisis import Excepcion, analizar, propagar, resolver
from motor.deteccion import Deteccion
from motor.entidades import agrupar, canonica


def marcar(texto, *valores):
    """Detecciones del modelo a partir de (infotipo, valor): la primera aparición de cada uno."""
    return [Deteccion(i := texto.index(v), i + len(v), t, origen="llm") for t, v in valores]


def ver(texto, hallazgos):
    return [(h.infotipo, texto[h.inicio : h.fin]) for h in hallazgos]


def de(texto, modelo=(), **kw):
    return analizar(texto, reglas.detectar(texto), marcar(texto, *modelo), **kw)


# --- Entidades


@pytest.mark.parametrize(
    ("infotipo", "formas"),
    [
        ("PERSONA", ["D. Juan Pérez Gil", "JUAN PEREZ GIL", "Pérez Gil, Juan", "Sr. D. Juan  Pérez Gil"]),
        ("PERSONA", ["D.ª Núria de la Peña", "PEÑA, NÚRIA"]),
        ("TELEFONO", ["+34 600 000 123", "600000123", "0034-600-000-123"]),
        ("DNI", ["12.345.678-z", "12345678Z"]),
        ("DNI", ["1234567L", "01234567-L"]),
        ("FECHA", ["1 de marzo de 2024", "01/03/2024", "1-3-24", "2024-03-01", "1 de març de 2024", "1º marzo 2024"]),
        ("ORGANIZACION", ["Garzalba, S.L.", "GARZALBA SL", "Garzalba"]),
        ("URL", ["https://www.example.org/", "example.org"]),
        ("IBAN", ["ES91 2100 0418 4502 0005 1332", "es9121000418450200051332"]),
    ],
)  # fmt: skip
def test_las_variantes_son_el_mismo_dato(infotipo, formas):
    assert len({canonica(infotipo, f) for f in formas}) == 1


@pytest.mark.parametrize(
    ("infotipo", "uno", "otro"),
    [
        ("PERSONA", "Ana Ruiz", "Ana Ruano"),
        ("FECHA", "01/02/2024", "02/01/2024"),
        ("FECHA", "2024-01-02T10:00:00", "2024-01-02T11:00:00"),
        ("DNI", "12345678Z", "12345679S"),
        ("ORGANIZACION", "Garzalba Sur, S.L.", "Garzalba, S.L."),
    ],
)
def test_datos_distintos(infotipo, uno, otro):
    assert canonica(infotipo, uno) != canonica(infotipo, otro)


def test_un_nombre_incompleto_se_une_a_la_unica_persona_posible():
    g = agrupar([("PERSONA", v) for v in ("Juan Pérez López", "Sr. Pérez", "D. Juan Pérez", "Ana Ruiz")])
    assert g[0] == g[1] == g[2] != g[3]


def test_un_nombre_ambiguo_queda_aparte():
    g = agrupar([("PERSONA", v) for v in ("Juan Pérez López", "Ana Pérez Gil", "Sr. Pérez")])
    assert len(set(g)) == 3


# --- Excepciones


def test_exceptuar_un_lugar_no_deja_visible_la_calle():
    texto = "Vive en Calle Valencia, 12, de Valencia."
    modelo = [("LUGAR", "Valencia"), ("DOMICILIO", "Calle Valencia, 12")]
    modelo = [*marcar(texto, *modelo), Deteccion(31, 39, "LUGAR", origen="llm")]
    assert ("LUGAR", "Valencia") in ver(texto, analizar(texto, [], modelo))
    h = analizar(texto, [], modelo, excepciones=[Excepcion("valencia")])
    assert ver(texto, h) == [("DOMICILIO", "Calle Valencia, 12")]


@pytest.mark.parametrize(
    ("excepcion", "infotipo", "valor", "afecta"),
    [
        (Excepcion("malaga"), "LUGAR", "MÁLAGA", True),
        (Excepcion("Málaga", tildes=True), "LUGAR", "Malaga", False),
        (Excepcion("Málaga", tildes=True), "LUGAR", "MÁLAGA", True),
        (Excepcion("Rosa", mayusculas=True), "PERSONA", "ROSA", False),
        (Excepcion("Juan Pérez"), "PERSONA", "D. Juan Pérez", True),
        (Excepcion("Juan Pérez"), "PERSONA", "Juan Pérez Gil", False),
        (Excepcion("Pérez"), "PERSONA", "Juan Pérez", False),
        (Excepcion("Ayuntamiento", completa=False), "ORGANIZACION", "Ayuntamiento de Ávila", True),
        (Excepcion("Ayunta", completa=False), "ORGANIZACION", "Ayuntamiento de Ávila", False),
        (Excepcion("Ávila", infotipos=frozenset({"LUGAR"})), "PERSONA", "Ávila", False),
        (Excepcion("Garzalba S.L."), "ORGANIZACION", "Garzalba, S.L.", True),
        (Excepcion(" . "), "LUGAR", ".", False),
        (Excepcion(""), "LUGAR", "x", False),
    ],
)
def test_excepciones(excepcion, infotipo, valor, afecta):
    assert excepcion.afecta(infotipo, valor) is afecta


# --- Propagación


def test_un_dato_se_oculta_en_todo_el_documento():
    texto = "Pasaporte AAA123456 de Ana Ruiz Gil. Se archiva AAA-123456. ANA RUIZ firma. Ruiz Gil, Ana. El ruiz señor."
    h = de(texto, [("PERSONA", "Ana Ruiz Gil")])
    assert ver(texto, h) == [
        ("PASAPORTE", "AAA123456"),
        ("PERSONA", "Ana Ruiz Gil"),
        ("PASAPORTE", "AAA-123456"),
        ("PERSONA", "ANA RUIZ"),
        ("PERSONA", "Ruiz Gil"),
    ]
    assert len({x.entidad for x in h}) == 2


def test_no_se_propaga_a_palabras_corrientes():
    texto = "Firma Rosa. Una rosa y un rosal. ROSA asiste. Rosalía no. En el km 12."
    h = de(texto, [("PERSONA", "Rosa"), ("LUGAR", "km")])
    assert ver(texto, h) == [("PERSONA", "Rosa"), ("PERSONA", "ROSA"), ("LUGAR", "km")]


def test_la_propagacion_respeta_las_excepciones():
    texto = "Firma Ana Ruiz Gil. Luego Ana Ruiz."
    h = de(texto, [("PERSONA", "Ana Ruiz Gil")], excepciones=[Excepcion("Ana Ruiz")])
    assert ver(texto, h) == [("PERSONA", "Ana Ruiz Gil")]


def test_los_signos_finales_forman_parte_del_dato():
    texto = "Garzalba, S.L. y después GARZALBA, S.L., otra vez"
    assert (
        ver(texto, propagar(texto, marcar(texto, ("ORGANIZACION", "Garzalba, S.L."))))[1][1]
        == "GARZALBA, S.L."
    )


# --- Solapamientos


def test_prevalece_la_mas_larga_y_se_conserva_lo_que_sobresale():
    texto = "Calle Ana Ruiz, 3 Madrid"
    ds = [Deteccion(0, 17, "DOMICILIO"), Deteccion(6, 14, "PERSONA"), Deteccion(16, 24, "LUGAR")]
    assert ver(texto, resolver(texto, ds)) == [("DOMICILIO", "Calle Ana Ruiz, 3"), ("LUGAR", "Madrid")]


def test_a_igual_extension_decide_la_confianza():
    texto = "12345678Z"
    ds = [Deteccion(0, 9, "CSV", 0.7), Deteccion(0, 9, "DNI", 0.95)]
    assert ver(texto, resolver(texto, ds)) == [("DNI", texto)]


def test_resolver_no_descubre_texto_ni_deja_solapes():
    azar = random.Random(3)
    for _ in range(300):
        texto = "".join(azar.choice("ab ,") for _ in range(40))
        ds = [
            Deteccion(i := azar.randrange(39), azar.randrange(i + 1, 41), azar.choice("XYZ"), azar.random())
            for _ in range(azar.randrange(1, 8))
        ]
        finales = resolver(texto, ds)
        assert all(a.fin <= b.inicio for a, b in itertools.pairwise(finales))
        antes = {i for d in ds for i in range(d.inicio, d.fin) if texto[i].isalnum()}
        assert antes == {i for d in finales for i in range(d.inicio, d.fin) if texto[i].isalnum()}


def test_texto_largo():
    texto = "".join(f"Consta {n:08d}X y persona{n}@example.com, Ana Ruiz{n % 900}. " for n in range(6000))
    t0 = time.perf_counter()
    assert len(de(texto)) >= 6000
    assert time.perf_counter() - t0 < 20
