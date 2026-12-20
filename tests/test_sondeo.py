"""Consulta periódica del estado, más espaciada mientras no cambia nada."""

from django.test import RequestFactory

from nucleo.sondeo import MAXIMO, MINIMO, sondeo

# --- Consulta periódica


def _peticion(**cabeceras):
    return RequestFactory().get("/", headers=cabeceras)


def test_el_sondeo_se_espacia_mientras_no_cambia_nada():
    primero = sondeo(_peticion(), ("en_cola", 0))
    assert primero["espera"] == MINIMO
    espera, huella = primero["espera"], primero["huella"]
    for _ in range(10):
        s = sondeo(_peticion(**{"X-Sondeo-Huella": huella, "X-Sondeo-Espera": str(espera)}), ("en_cola", 0))
        assert s["espera"] >= espera
        espera = s["espera"]
    assert espera == MAXIMO
    cambiado = sondeo(
        _peticion(**{"X-Sondeo-Huella": huella, "X-Sondeo-Espera": str(espera)}), ("en_proceso", 5)
    )
    assert cambiado["espera"] == MINIMO


def test_el_sondeo_ignora_una_espera_no_valida():
    assert sondeo(_peticion(**{"X-Sondeo-Espera": "mucho"}), 1)["espera"] == MINIMO
