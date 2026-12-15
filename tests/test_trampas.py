"""El circuito completo no deja ningún dato en ninguna de las trampas del corpus de evaluación.

Cada trampa esconde un nombre y un DNI en un elemento distinto del PDF: texto invisible, capas,
imágenes recortadas, metadatos, adjuntos, versiones anteriores… El resultado se revisa con el inspector
de la evaluación, que no comparte código con el motor.
"""

import io

import pikepdf
import pymupdf
import pytest

from evaluacion.corpus.__main__ import generar
from evaluacion.limpieza.inspector import inspeccionar
from motor.aislado import ejecutar
from motor.analisis import Hallazgo
from motor.extraccion import Extraido, extraer, tachaduras
from motor.limpieza import limpiar, nombre_de_salida
from motor.localizar import Localizador
from motor.ocr import reconocer
from motor.rasterizar import rasterizar
from motor.redaccion import preparar, tachar
from motor.verificacion import comprobar, contenido


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    destino = tmp_path_factory.mktemp("corpus")
    return destino, generar(destino, semilla=3, variantes=1)


def tachar_valores(datos: bytes, valores: list[str]) -> tuple[bytes, dict]:
    info, preparado = preparar(datos)
    e = Extraido(extraer(preparado))
    for n in e.necesita_ocr():
        e.anadir_ocr(reconocer(preparado, pagina=n, zonas=e.paginas[n]["ocr"], idiomas=["spa"]))
    buscador = Localizador(e.texto)
    tramos = sorted({t for v in valores for t in buscador.buscar(v)})
    hallazgos, fin = [], -1
    for a, b in tramos:
        if a >= fin:  # sin solapamientos
            hallazgos.append(Hallazgo(a, b, "X", e.texto[a:b]))
            fin = b
    t = tachaduras(e, hallazgos, ["█"] * len(hallazgos))
    _informe, tachado = tachar(preparado, tachaduras=t)
    return tachado, info


def anonimizar(datos: bytes, valores: list[str], seguro: bool = False) -> tuple[bytes, dict]:
    tachado, info = tachar_valores(datos, valores)
    informe, limpio = limpiar(tachado, valores=valores)
    if seguro:
        _, limpio = rasterizar(limpio, capa_texto=True)
    return limpio, info | informe


def _trampas():
    from evaluacion.corpus import trampa

    return list(trampa.TRAMPAS | trampa.SOBRE_FICHERO)


@pytest.mark.parametrize("seguro", [False, True], ids=["normal", "seguro"])
@pytest.mark.parametrize("id", _trampas())
def test_la_trampa_no_deja_datos(corpus, id, seguro):
    destino, indice = corpus
    [t] = [t for t in indice["trampas"] if t["id"] == id]
    valores = list(dict.fromkeys([a["valor"] for a in t["anotaciones"]] + t["ocultos"]))
    resultado, informe = anonimizar((destino / t["pdf"]).read_bytes(), valores, seguro)
    assert inspeccionar(resultado, valores) == {}
    assert (
        comprobar(contenido(resultado)["lugares"], valores) == []
    )  # la verificación tampoco da falsos fallos
    if id == "firma_digital":
        assert informe["firmado"]
    if id == "codigo_qr":
        assert informe["codigos"] >= 1


@pytest.mark.parametrize("id", _trampas())
def test_la_verificacion_ve_lo_mismo_que_el_inspector(corpus, id):
    """Sin la limpieza, varias trampas conservan el dato: la verificación lo encuentra donde el inspector."""
    destino, indice = corpus
    [t] = [t for t in indice["trampas"] if t["id"] == id]
    valores = list(dict.fromkeys([a["valor"] for a in t["anotaciones"]] + t["ocultos"]))
    tachado, _info = tachar_valores((destino / t["pdf"]).read_bytes(), valores)
    mismo = {"páginas": "aspecto"}  # el inspector llama «aspecto» a la página leída con OCR
    vistos = {mismo.get(f["lugar"], f["lugar"]) for f in comprobar(contenido(tachado)["lugares"], valores)}
    assert vistos == set(inspeccionar(tachado, valores))


def test_el_resultado_solo_conserva_lo_necesario(corpus):
    destino, indice = corpus
    [t] = [t for t in indice["trampas"] if t["id"] == "metadatos"]
    resultado, _ = anonimizar((destino / t["pdf"]).read_bytes(), t["ocultos"])
    with pikepdf.open(io.BytesIO(resultado)) as pdf:
        assert set(pdf.Root.keys()) <= {"/Type", "/Pages", "/Lang", "/OCProperties"}
        assert not {"/Info", "/Prev", "/Encrypt"} & set(pdf.trailer.keys())
        assert resultado.count(b"%%EOF") == 1
    with pymupdf.open(stream=resultado) as doc:
        assert doc.page_count >= 1 and doc[0].get_text().strip()


def test_conservar_los_codigos(corpus):
    destino, indice = corpus
    [t] = [t for t in indice["trampas"] if t["id"] == "codigo_qr"]
    _info, preparado = preparar((destino / t["pdf"]).read_bytes())
    informe, _ = limpiar(preparado, valores=[], conservar_codigos=True)
    assert informe["codigos"] == 0


def test_nombre_de_salida():
    assert nombre_de_salida(7, "anonimizar") == "documento-007-anonimizado.pdf"
    assert nombre_de_salida(12, "pseudonimizar") == "documento-012-pseudonimizado.pdf"


def test_en_el_proceso_aislado(corpus):
    destino, indice = corpus
    [t] = [t for t in indice["trampas"] if t["id"] == "imagen_exif"]
    _info, preparado = preparar((destino / t["pdf"]).read_bytes())
    informe, limpio = ejecutar(
        "motor.limpieza:limpiar", preparado, memoria_mb=1024, segundos=120, valores=t["ocultos"]
    )
    # Sin tachar, el dato sigue en el texto de la página, pero ya no en los metadatos de la imagen.
    assert set(inspeccionar(preparado, t["ocultos"], visual=False)) >= {"flujos", "fichero"}
    assert set(inspeccionar(limpio, t["ocultos"], visual=False)) <= {"texto", "texto partido"}
    assert informe == {"codigos": 0, "imagenes": 0}
