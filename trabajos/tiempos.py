"""Tiempo de cada fase del proceso de un documento, para el log y las métricas. No contiene nada del documento."""

import time
from contextlib import contextmanager
from contextvars import ContextVar

_fases: ContextVar[dict[str, float] | None] = ContextVar("fases", default=None)


def empezar() -> dict[str, float]:
    """Empieza a medir las fases del documento que se procesa ahora."""
    fases: dict[str, float] = {}
    _fases.set(fases)
    return fases


@contextmanager
def fase(nombre: str):
    fases, t0 = _fases.get(), time.perf_counter()
    try:
        yield
    finally:
        if fases is not None:
            fases[nombre] = fases.get(nombre, 0.0) + time.perf_counter() - t0


def resumen(fases: dict[str, float], total: float) -> str:
    """«95.3 s en total: modelo 80.1 s, verificar 12.0 s, …», de la fase más lenta a la más rápida."""
    partes = [f"{n} {s:.1f} s" for n, s in sorted(fases.items(), key=lambda f: -f[1])]
    partes.append(f"resto {max(0.0, total - sum(fases.values())):.1f} s")
    return f"{total:.1f} s en total: " + ", ".join(partes)


def publicar(fases: dict[str, float], total: float) -> None:
    """Suma las duraciones a las métricas comunes (ver `nucleo.contadores`): fase a fase y el total."""
    from nucleo import contadores

    valores = {f"{n}:segundos": s for n, s in fases.items()} | {f"{n}:n": 1 for n in fases}
    contadores.sumar("fases", valores | {"total:segundos": total, "total:n": 1})
