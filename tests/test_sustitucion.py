import random
import re

import pytest

from motor import reglas
from motor.analisis import Hallazgo, analizar
from motor.deteccion import Deteccion
from motor.infotipos import INFOTIPOS
from motor.sustitucion import ETIQUETAS, MASCARAS, MODOS, Modo, Procedimiento, Sustituidor, _Ficticios

A, P = Procedimiento.ANONIMIZAR, Procedimiento.PSEUDONIMIZAR
E, T, S = Modo.ENMASCARAR, Modo.TOKENIZAR, Modo.SUSTITUIR
TEXTO = "D. Juan Pérez Gil (99000001H) y Ana Ruiz. Firma: Juan Pérez, DNI 99.000.001-H."


def hallar(texto, *personas):
    modelo = [
        Deteccion(m.start(), m.end(), "PERSONA") for p in personas for m in re.finditer(re.escape(p), texto)
    ]
    return analizar(texto, reglas.detectar(texto), modelo)


def transformar(procedimiento, modo, **kw):
    s = Sustituidor(procedimiento, modo, **kw)
    r = s.transformar(TEXTO, hallar(TEXTO, "D. Juan Pérez Gil", "Ana Ruiz", "Juan Pérez"))
    return s, r


def test_anonimizar_con_mascara():
    s, r = transformar(A, E)
    assert r.texto == "***** (*****) y *****. Firma: *****, DNI *****."
    assert not s.entidades
    assert transformar(A, E, mascara="barra")[1].texto.startswith("█████ (█████)")


def test_anonimizar_con_tokens_no_relaciona_las_apariciones():
    s, r = transformar(A, T)
    assert r.texto == "[PER] ([DNI]) y [PER]. Firma: [PER], DNI [DNI]."
    assert not s.entidades


def test_pseudonimizar_con_tokens():
    s, r = transformar(P, T)
    assert r.texto == "[PER_1] ([DNI_1]) y [PER_2]. Firma: [PER_1], DNI [DNI_1]."
    assert [(e.sustituto, e.originales) for e in s.entidades.values()] == [
        ("[PER_1]", ["D. Juan Pérez Gil", "Juan Pérez"]),
        ("[DNI_1]", ["99000001H", "99.000.001-H"]),
        ("[PER_2]", ["Ana Ruiz"]),
    ]


def test_anonimizar_con_datos_ficticios_no_guarda_nada():
    s, r = transformar(A, S)
    assert not s.entidades
    assert len(set(r.sustitutos)) == 5  # tampoco relaciona las apariciones
    assert not re.search("Juan|Pérez|Gil|Ana|Ruiz|99000001|99.000.001", r.texto)


def test_pseudonimizar_con_datos_ficticios():
    s, r = transformar(P, S)
    juan, dni, ana, otra_vez, otro_dni = r.sustitutos
    assert juan == otra_vez != ana
    assert dni == otro_dni
    assert len(s.entidades) == 3


def test_los_tramos_senalan_los_sustitutos():
    _, r = transformar(P, S)
    assert [r.texto[a:b] for a, b, _ in r.tramos] == r.sustitutos


def test_enmascarar_no_sirve_para_pseudonimizar():
    assert E not in MODOS[P]
    with pytest.raises(ValueError, match="no válida"):
        Sustituidor(P, E)


def test_la_mascara_no_revela_la_longitud():
    for mascara, valor in MASCARAS.items():
        s = Sustituidor(A, E, mascara=mascara)
        for n in (1, 50):
            texto = "x" * n
            assert s.transformar(texto, [Hallazgo(0, n, "PERSONA", "PERSONA:x")]).texto == valor


def test_coherencia_entre_documentos():
    uno, _ = transformar(P, T)
    dos = Sustituidor(P, T, entidades=uno.entidades)
    texto = "Eva Sanz y Ana Ruiz"
    assert dos.transformar(texto, hallar(texto, "Eva Sanz", "Ana Ruiz")).texto == "[PER_3] y [PER_2]"


def test_un_token_que_ya_esta_en_el_documento():
    texto = "El [PER_1] es Ana Ruiz"
    assert Sustituidor(P, T).transformar(texto, hallar(texto, "Ana Ruiz")).texto == "El [PER_1] es [PER_2]"


def test_infotipos_propios():
    h = [Hallazgo(0, 3, "POLIZA", "POLIZA:a1"), Hallazgo(4, 7, "POLIZA", "POLIZA:a2")]
    assert Sustituidor(P, T, etiquetas={"POLIZA": "POL"}).transformar("A-1 A-2", h).texto == "[POL_1] [POL_2]"
    assert re.fullmatch(r"(FICTICIO-\d{6} ?){2}", Sustituidor(P, S).transformar("A-1 A-2", h).texto)


def test_hallazgos_solapados():
    with pytest.raises(ValueError, match="solapan"):
        Sustituidor(A, E).transformar("abcdef", [Hallazgo(0, 3, "X", "1"), Hallazgo(2, 5, "X", "2")])


def test_todos_los_infotipos_tienen_etiqueta():
    assert set(ETIQUETAS) == set(INFOTIPOS)
    assert len(set(ETIQUETAS.values())) == len(ETIQUETAS)


@pytest.mark.parametrize(
    "infotipo", ["DNI", "NIE", "CIF", "NSS", "IBAN", "CCC", "TARJETA", "TELEFONO", "MATRICULA"]
)
def test_los_identificadores_ficticios_no_son_validos(infotipo):
    """Las reglas solo dan confianza alta a los que tienen el control correcto."""
    f = _Ficticios(random.Random(1))
    for _ in range(300):
        valor = f.crear(infotipo)
        fiables = [d for d in reglas.detectar(valor) if d.confianza > 0.8 and d.fin - d.inicio == len(valor)]
        assert not fiables, valor


def test_dominios_reservados():
    f = _Ficticios(random.Random(1))
    assert f.crear("EMAIL").endswith("@example.com")
    assert f.crear("URL").startswith("https://www.example.com/")


def test_un_ficticio_nunca_coincide_con_los_originales():
    class Repite(random.Random):
        """Propone primero siempre lo mismo, que está en el documento."""

        n = 0

        def choice(self, opciones):
            self.n += 1
            return opciones[0] if self.n < 20 else super().choice(opciones)

        def sample(self, opciones, k):
            return opciones[:k] if self.n < 20 else super().sample(opciones, k)

    texto = "Adela Abellán Aguirre"
    r = Sustituidor(P, S, azar=Repite(1)).transformar(texto, hallar(texto, texto))
    assert not re.search("Adela|Abellán|Aguirre", r.texto)


def test_muchos_datos_distintos():
    """Aunque se agoten los ficticios de un tipo, no se repite ninguno."""
    n = 3000
    texto = " ".join(f"L{i:04d}" for i in range(n))
    h = [Hallazgo(6 * i, 6 * i + 5, "LUGAR", f"LUGAR:l{i:04d}") for i in range(n)]
    assert len(set(Sustituidor(P, S, azar=random.Random(1)).transformar(texto, h).sustitutos)) == n
