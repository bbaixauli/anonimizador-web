"""Tiempo de cada fase del proceso, para el log."""

from trabajos import tiempos


def test_las_fases_se_suman_y_se_ordenan_de_la_mas_lenta_a_la_mas_rapida(monkeypatch):
    reloj = iter([0.0, 2.0, 10.0, 11.5, 20.0, 23.0])
    monkeypatch.setattr(tiempos.time, "perf_counter", lambda: next(reloj))
    fases = tiempos.empezar()
    with tiempos.fase("verificar"):
        pass
    with tiempos.fase("modelo"):
        pass
    with tiempos.fase("verificar"):
        pass
    assert fases == {"verificar": 5.0, "modelo": 1.5}
    assert tiempos.resumen(fases, 10.0) == "10.0 s en total: verificar 5.0 s, modelo 1.5 s, resto 3.5 s"


def test_sin_empezar_no_se_mide_nada():
    tiempos._fases.set(None)
    with tiempos.fase("modelo"):
        pass
    assert tiempos._fases.get() is None
