import base64
import io
import json

import httpx
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from evaluacion.corpus.__main__ import generar
from evaluacion.deteccion.llm import ErrorLLM
from evaluacion.limpieza.buscar import buscar, buscar_aproximado, comprobar_ocr
from evaluacion.ocr import __main__ as programa
from evaluacion.ocr.combinar import combinar, en_lineas
from evaluacion.ocr.medidas import CUBIERTO, cubierta, mascara
from evaluacion.ocr.pagina import Palabra, corregir, leer, llevar_al_original
from evaluacion.ocr.vision import CONVENCIONES, LectorVision, Linea, interpretar, preparar


def sin_ocr() -> str:
    try:
        comprobar_ocr()
    except RuntimeError as e:
        return str(e)
    return ""


con_ocr = pytest.mark.skipif(bool(sin_ocr()), reason=sin_ocr() or "OCR disponible")


def palabras(*filas):
    """Palabras de 10 puntos por letra a partir de (x, y, texto)."""
    salida = []
    for n, (x, y, texto) in enumerate(filas):
        for t in texto.split():
            x1 = x + 10 * len(t)
            salida.append(Palabra(t, ((x, y), (x1, y), (x1, y + 20), (x, y + 20)), n, confianza=90))
            x = x1 + 10
    return salida


def textos(ps):
    return [p.texto for p in ps]


# --- Corrección de la página


def pagina(ancho=1000, alto=1400):
    img = Image.new("L", (ancho, alto), 255)
    d = ImageDraw.Draw(img)
    fuente = ImageFont.load_default(30)
    for n in range(24):
        d.text((90, 80 + 50 * n), f"Linea {n} del documento administrativo de prueba", fill=0, font=fuente)
    d.text((90, 1300), "MARCADOR", fill=0, font=fuente)
    return img


@con_ocr
@pytest.mark.parametrize("cuartos", [0, 1, 2, 3])
@pytest.mark.parametrize(("angulo", "ppp"), [(0, 300), (2, 300), (-1.5, 150)])
def test_la_posicion_vuelve_a_la_imagen_original(cuartos, angulo, ppp):
    """Se lee una palabra en la página corregida y debe caer sobre su tinta en la imagen torcida."""
    limpia = pagina()
    solo = np.array(limpia)
    solo[:1280] = 255  # únicamente el marcador
    giros = [None, Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270]

    def torcer(img):
        img = img.rotate(angulo, resample=Image.Resampling.BICUBIC, fillcolor=255)
        return img.transpose(giros[cuartos]) if cuartos else img

    torcida = torcer(limpia)
    ys, xs = np.nonzero(np.array(torcer(Image.fromarray(solo))) < 100)
    c = corregir(torcida, ppp)
    assert c.cuartos == (4 - cuartos) % 4 and abs(c.inclinacion + angulo) <= 0.3
    situadas = llevar_al_original(leer(c.img).palabras, c)
    (marcador,) = [p for p in situadas if p.texto == "MARCADOR"]
    m = mascara(torcida.size, [marcador.cuad], 4)
    assert cubierta(m, np.stack([xs, ys], 1)) >= CUBIERTO
    assert m.mean() < 0.02


# --- Búsqueda con erratas


@pytest.mark.parametrize(
    ("leido", "valor"),
    [("jordi.penaEcorreo.example.org", "jordi.pena@correo.example.org"), ("990052671", "99005267l"),
     ("Goikoetyea Peña", "Goikoetxea Peña"), ("ROSELL, ÍÑNIGO", "ROSELL, ÍÑIGO"), ("ROSEL, IÑIGO", "ROSELL, ÍÑIGO")],
)  # fmt: skip
def test_buscar_aproximado(leido, valor):
    u = palabras((0, 0, f"antes {leido} después"))
    assert not buscar(u, valor)
    (h,) = buscar_aproximado(u, valor)
    assert textos(h) == leido.split()


def test_buscar_aproximado_tiene_limites():
    assert not buscar_aproximado(palabras((0, 0, "Ena Ruiz")), "Ana")
    assert not buscar_aproximado(palabras((0, 0, "99005267L")), "99115267L")
    assert not buscar_aproximado([], "99005267L")


def test_buscar_aproximado_encuentra_varias_apariciones():
    u = palabras((0, 0, "99005267L y 9900S267L"), (0, 40, "final 99005267"))
    assert [textos(h) for h in buscar_aproximado(u, "99005267L")] == [
        ["99005267L"],
        ["9900S267L"],
        ["99005267"],
    ]


# --- Combinación


def test_la_palabra_corregida_toma_la_posicion_de_la_leida():
    leidas = palabras((0, 0, "DNI 990052671 de Ana"))
    c = combinar(leidas, [Linea("DNI 99005267l de Ana")])
    (h,) = buscar(c.palabras, "99005267L")
    assert h[0].cuad == leidas[1].cuad
    assert not c.sin_situar and not c.aproximadas


def test_una_palabra_no_leida_ocupa_el_hueco_entre_sus_vecinas():
    leidas = palabras((0, 0, "Firma"), (300, 0, "fin"))
    c = combinar(leidas, [Linea("Firma Ana Ruiz fin")])
    (h,) = buscar(c.palabras, "Ana Ruiz")
    assert (h[0].cuad[0][0], h[0].cuad[1][0]) == (50, 300)
    assert c.aproximadas == 2


def test_si_no_hay_hueco_se_usa_la_linea_completa():
    leidas = palabras((0, 0, "Firma fin"))
    c = combinar(leidas, [Linea("Firma Ana fin")])
    (h,) = buscar(c.palabras, "Ana")
    assert (h[0].cuad[0][0], h[0].cuad[1][0]) == (0, leidas[-1].cuad[1][0])


def test_una_linea_que_no_esta_en_la_pagina_no_se_situa():
    c = combinar(
        palabras((0, 0, "Solicitud general")), [Linea("Solicitud general"), Linea("Texto inventado 123")]
    )
    assert textos(c.palabras) == ["Solicitud", "general"]
    assert c.sin_situar == ["Texto inventado 123"]


def test_las_celdas_pueden_llegar_juntas_o_separadas():
    leidas = palabras((0, 0, "RUIZ ANA"), (300, 2, "990052671"), (600, 1, "900,00"), (0, 40, "GIL EVA"))
    for lineas in (
        ["RUIZ ANA | 99005267l | 900,00", "GIL EVA"],
        ["RUIZ ANA", "99005267l", "900,00", "GIL EVA"],
        ["RUIZ ANA", "GIL EVA", "99005267l", "900,00"],
    ):
        c = combinar(leidas, [Linea(x) for x in lineas])
        (h,) = buscar(c.palabras, "99005267L")
        assert h[0].cuad == leidas[2].cuad, lineas
        assert not c.sin_situar


def test_combinar_sin_lecturas():
    assert combinar([], [Linea("algo")]).sin_situar == ["algo"]
    assert not combinar(palabras((0, 0, "algo")), []).palabras


def test_en_lineas_une_celdas_y_separa_filas():
    ps = palabras((300, 3, "B"), (0, 0, "A"), (0, 30, "C"))
    assert [textos(x) for x in en_lineas(ps)] == [["A", "B"], ["C"]]


# --- Modelo con visión


def test_interpretar():
    r = '{"lineas": [{"texto": "a", "caja": [1, 2, 3, 4]}, {"texto": "b", "caja": [1]}, {"texto": " "}, {"texto": "c"}]}'
    esperado = [Linea("a", (1, 2, 3, 4)), Linea("b"), Linea("c")]
    assert interpretar(r) == interpretar(f"```json\n{r}\n```") == esperado
    for malo in ("", "texto", "[]", '{"lineas": [{"caja": []}]}', '{"lineas": [{"texto": 3}]}', r[:-3]):
        with pytest.raises(ErrorLLM):
            interpretar(malo)


def test_preparar_limita_el_tamano_sin_ampliar():
    assert preparar(Image.new("L", (4000, 1000)), 2000)[0].size == (2000, 500)
    assert preparar(Image.new("L", (400, 100)), 2000)[0].size == (400, 100)


def respuesta(lineas, **extra):
    contenido = json.dumps({"lineas": lineas})
    return httpx.Response(200, json={
        "choices": [{"message": {"content": contenido}, "finish_reason": "stop"} | extra],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50},
    })  # fmt: skip


def lector(manejador, **kw):
    cliente = httpx.Client(base_url="http://litellm.example/v1/", transport=httpx.MockTransport(manejador))
    return LectorVision(cliente, "m", espera=0, **kw)


def test_lector_envia_la_imagen_y_reintenta():
    peticiones = []

    def servidor(r):
        peticiones.append(json.loads(r.content))
        return (
            httpx.Response(503) if len(peticiones) == 1 else respuesta([{"texto": "a", "caja": [0, 0, 9, 9]}])
        )

    t = lector(servidor).leer(Image.new("L", (30, 20), 200))
    assert t.lineas == [Linea("a", (0, 0, 9, 9))] and t.tokens == (100, 50)
    url = peticiones[1]["messages"][0]["content"][1]["image_url"]["url"]
    assert Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))).size == (30, 20)


@pytest.mark.parametrize(
    ("r", "motivo"),
    [(httpx.Response(400, text="no admite imágenes"), "no admite imágenes"), (httpx.Response(500), "HTTP 500"),
     (respuesta([], finish_reason="length"), "cortada")],
)  # fmt: skip
def test_lector_informa_de_los_errores(r, motivo):
    with pytest.raises(ErrorLLM, match=motivo):
        lector(lambda _: r).leer(Image.new("L", (30, 20)))


# --- Programa completo con un modelo simulado


@con_ocr
@pytest.mark.parametrize("convencion", ["0-1000, x y", "0-1000, y x", "píxeles, x y"])
def test_programa_completo(tmp_path, monkeypatch, convencion):
    generar(tmp_path / "corpus", 1, 1)
    paginas = programa.cargar(tmp_path / "corpus")[:3]  # páginas 1 y 2 de «limpio» y 1 de «inclinado»
    monkeypatch.setattr(programa, "cargar", lambda corpus: paginas)
    pendientes = iter(enumerate(paginas))

    def servidor(r):
        n, p = next(pendientes)
        if n == 1:
            return httpx.Response(400, text="página rechazada")
        url = json.loads(r.content)["messages"][0]["content"][1]["image_url"]["url"]
        w, h = Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))).size
        lineas = []
        e = w / p.corregida.img.width
        for palabra in en_lineas(p.lectura.palabras):
            x0, y0, x1, y1 = (palabra[0].cuad[0][0], min(q.cuad[0][1] for q in palabra),
                              palabra[-1].cuad[2][0], max(q.cuad[2][1] for q in palabra))  # fmt: skip
            c = [(x0 - 9) * e, (y0 - 9) * e, (x1 + 9) * e, (y1 + 9) * e]
            if convencion.startswith("0-1000"):
                c = [c[0] * 1000 / w, c[1] * 1000 / h, c[2] * 1000 / w, c[3] * 1000 / h]
            if convencion.endswith("y x"):
                c = [c[1], c[0], c[3], c[2]]
            lineas.append({"texto": " ".join(textos(palabra)), "caja": c})
        return respuesta([*lineas, {"texto": "Frase inventada por el modelo", "caja": None}])

    cliente = httpx.Client(base_url="http://x/v1/", transport=httpx.MockTransport(servidor))
    monkeypatch.setattr(programa, "conectar", lambda espera: cliente)
    informe = tmp_path / "ocr.md"
    argumentos = ["--corpus", str(tmp_path / "corpus"), "--informe", str(informe)]
    monkeypatch.setattr(
        "sys.argv", ["x", *argumentos, "--limite", "3", "--modelos", "falso", "--concurrencia", "1"]
    )
    programa.main()
    texto = informe.read_text(encoding="utf-8")
    assert "{{" not in texto
    assert f"| falso | {convencion} |" in texto
    assert "página rechazada" in texto and "Frase inventada por el modelo" in texto
    assert "| falso | 1 de 3 |" in texto


@con_ocr
def test_la_combinacion_no_pierde_datos_que_tesseract_habia_leido(tmp_path):
    generar(tmp_path / "corpus", 1, 1)
    for p in programa.cargar(tmp_path / "corpus")[2:8]:
        m = programa.evaluar_tesseract(p).medidas
        assert m[programa.IDEAL].borrables >= m[programa.CORREGIDO].borrables > 0
        assert m[programa.CORREGIDO].situados == m[programa.CORREGIDO].datos


def test_las_convenciones_equivalen():
    w, h = 800, 400
    assert CONVENCIONES["0-1000, x y"]((500, 250, 1000, 500), w, h) == (400, 100, 800, 200)
    assert CONVENCIONES["0-1000, y x"]((250, 500, 500, 1000), w, h) == (400, 100, 800, 200)
