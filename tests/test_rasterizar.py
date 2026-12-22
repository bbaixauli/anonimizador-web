import io

import pikepdf
import pymupdf
import pytest

from evaluacion.limpieza.inspector import inspeccionar
from motor.aislado import ejecutar
from motor.rasterizar import rasterizar
from trabajos.formularios import Salida


def documento(giro=0) -> bytes:
    doc = pymupdf.open()
    p = doc.new_page(width=300, height=500)
    p.insert_text((50, 80), "Comparece Ana Ruiz hoy", fontsize=12)
    p.insert_text((50, 200), "Texto vertical", fontsize=10, rotate=90)
    doc.set_metadata({"author": "Ana Ruiz"})
    p.set_rotation(giro)
    return doc.tobytes()


def palabras(pag, girar=False):
    m = pag.rotation_matrix if girar else pymupdf.Identity
    return sorted((w[4], *(round(v) for v in pymupdf.Rect(w[:4]) * m)) for w in pag.get_text("words"))


@pytest.mark.parametrize("giro", [0, 90, 180, 270])
def test_la_capa_de_texto_coincide_con_lo_que_se_ve(giro):
    datos = documento(giro)
    informe, salida = rasterizar(datos)
    assert informe == {"paginas": 1, "tramos": 2}
    with pymupdf.open(stream=datos) as a, pymupdf.open(stream=salida) as b:
        assert b[0].rotation == 0 and b[0].rect == a[0].rect
        orig, nueva = palabras(a[0], girar=True), palabras(b[0])
        assert [w[0] for w in orig] == [w[0] for w in nueva]
        for w, v in zip(orig, nueva, strict=True):
            assert all(abs(x - y) <= 4 for x, y in zip(w[1:], v[1:], strict=True))


def test_sin_capa_de_texto_solo_hay_imagenes():
    informe, salida = rasterizar(documento(), capa_texto=False)
    assert informe["tramos"] == 0
    with pymupdf.open(stream=salida) as doc:
        assert doc[0].get_text().strip() == "" and len(doc[0].get_images()) == 1
        assert doc[0].get_fonts() == []


def test_no_conserva_nada_del_original():
    datos = documento()
    _informe, salida = rasterizar(datos, capa_texto=False)
    assert inspeccionar(salida, ["Ana Ruiz"], visual=False) == {}
    with pikepdf.open(io.BytesIO(datos)) as a, pikepdf.open(io.BytesIO(salida)) as b:
        assert "/Author" in a.trailer.Info
        assert "/Info" not in b.trailer or "/Author" not in b.trailer.Info
        originales = {bytes(o.read_raw_bytes()) for o in a.objects if isinstance(o, pikepdf.Stream)}
        assert not originales & {
            bytes(o.read_raw_bytes()) for o in b.objects if isinstance(o, pikepdf.Stream)
        }


def test_la_imagen_se_ve_como_el_original():
    datos = documento()
    _informe, salida = rasterizar(datos, capa_texto=False)
    with pymupdf.open(stream=datos) as a, pymupdf.open(stream=salida) as b:
        pa, pb = a[0].get_pixmap(dpi=50), b[0].get_pixmap(dpi=50)
        diferentes = sum(abs(x - y) > 96 for x, y in zip(pa.samples, pb.samples, strict=True))
        assert diferentes < len(pa.samples) * 0.01


def test_hoja_enorme_con_menos_resolucion():
    doc = pymupdf.open()
    doc.new_page(width=14400, height=14400)  # 5 × 5 metros
    _informe, salida = rasterizar(doc.tobytes())
    with pymupdf.open(stream=salida) as d:
        [img] = d[0].get_images()
        assert img[2] * img[3] <= 40_000_000


def test_en_el_proceso_aislado():
    informe, salida = ejecutar("motor.rasterizar:rasterizar", documento(), memoria_mb=1024, segundos=60)
    assert informe["paginas"] == 1 and salida.startswith(b"%PDF")


def test_salida_opcional():
    f = Salida({"capa_texto": "on"})
    assert f.is_valid() and f.cleaned_data == {
        "modo_seguro": False,
        "capa_texto": False,
        "conservar_codigos": False,
        "anonimizar_firmas": False,
        "anonimizar_logos": False,
        "anonimizar_sellos": False,
    }
    f = Salida({"modo_seguro": "on", "capa_texto": "on"})
    assert f.is_valid() and f.cleaned_data["modo_seguro"] and f.cleaned_data["capa_texto"]


def test_salida_obligatoria():
    f = Salida({}, obligatorio=True)
    assert f.fields["modo_seguro"].disabled
    assert f.is_valid() and f.cleaned_data["modo_seguro"]
