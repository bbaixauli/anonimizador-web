"""Informe de la evaluación en Markdown y datos en JSON."""

import json
import statistics
from pathlib import Path

from motor.infotipos import INFOTIPOS


def _pct(v: float | None) -> str:
    # Se trunca: un 99,96 % no debe leerse como 100 %.
    return "—" if v is None else f"{int(v * 1000) / 10:.1f} %".replace(".", ",")


def _num(v: float, decimales: int = 1) -> str:
    return f"{v:.{decimales}f}".replace(".", ",")


def _tabla(cabecera: list[str], filas: list[list[str]]) -> str:
    def linea(celdas):
        return "| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in celdas) + " |"

    return "\n".join([linea(cabecera), "|" + "---|" * len(cabecera), *map(linea, filas)])


def _config(p) -> str:
    return f"{p.modelo}, {p.tamano}/{p.solape}" if p.modelo else "—"


def resumen(pruebas) -> str:
    filas = []
    for p in pruebas:
        t = p.resultado.total
        filas.append([
            p.nombre, _config(p), _pct(t.exhaustividad), _pct(t.tipo), _pct(t.precision),
            f"{p.resultado.negativos_marcados}/{p.resultado.negativos}", len(p.fallidos or []),
        ])  # fmt: skip
    return _tabla(
        ["Estrategia", "Modelo, fragmento/solape", "Exhaustividad", "Tipo correcto", "Precisión",
         "Negativos marcados", "Casos fallidos"], filas)  # fmt: skip


def _rendimiento(pruebas) -> str:
    filas = []
    for p in (p for p in pruebas if p.nombre == "LLM"):
        u = p.uso
        lat = sorted(u.latencias)
        tokens = u.llamadas > 0 and u.sin_uso == 0 and not p.fallidos
        filas.append([
            _config(p), p.formato, _num(p.segundos / p.paginas),
            _num(statistics.median(lat)) if lat else "—",
            _num(lat[min(len(lat) - 1, int(len(lat) * 0.95))]) if lat else "—",
            round(u.tokens_entrada / p.paginas) if tokens else "n/d",
            round(u.tokens_salida / p.paginas) if tokens else "n/d",
            u.reintentos, len(u.no_localizadas),
        ])  # fmt: skip
    return _tabla(
        ["Modelo, fragmento/solape", "Formato", "s/página", "Latencia mediana (s)", "Latencia p95 (s)",
         "Tokens entrada/página", "Tokens salida/página", "Reintentos", "No localizadas"], filas)  # fmt: skip


def elegir(pruebas):
    """Mejor combinación sin fallos: primero exhaustividad, después precisión y después tiempo."""
    validas = [p for p in pruebas if p.nombre == "Reglas + LLM" and not p.fallidos]
    if not validas:
        return None
    return max(
        validas,
        key=lambda p: (p.resultado.total.exhaustividad or 0, p.resultado.total.precision or 0, -p.segundos),
    )


def _por_infotipo(p) -> str:
    filas = []
    for i, info in INFOTIPOS.items():
        r = p.resultado.por_infotipo.get(i)
        if not r or not (r.total or r.detecciones):
            continue
        cumple = "—" if r.exhaustividad is None else "sí" if r.exhaustividad >= info.objetivo else "**no**"
        filas.append([i, r.total, _pct(r.exhaustividad), _pct(info.objetivo), cumple, _pct(r.tipo),
                      _pct(r.precision)])  # fmt: skip
    return _tabla(
        ["Infotipo", "Datos", "Exhaustividad", "Objetivo", "Cumple", "Tipo correcto", "Precisión"], filas
    )


def _ejemplos(titulo: str, contador) -> str:
    if not contador:
        return f"{titulo}: ninguno."
    lineas = [f"- {v} (×{n})" for v, n in contador.most_common(15)]
    resto = len(contador) - 15
    return f"{titulo}:\n\n" + "\n".join(lineas) + (f"\n- … y {resto} más" if resto > 0 else "")


def markdown(pruebas, casos, args, ahora) -> str:
    con_llm = any(p.modelo for p in pruebas)
    mejor = elegir(pruebas)
    detalle = mejor or pruebas[0]
    datos = detalle.resultado.total.total
    partes = [
        "# Evaluación de la detección",
        f"Generado el {ahora:%d/%m/%Y} con `python -m evaluacion.deteccion`. Al repetir la evaluación se sobrescribe.",
        (
            f"Muestra: {len(casos)} casos, {args.agrupar} documentos por caso como máximo, "
            f"{_num(detalle.paginas)} páginas equivalentes de 3.000 caracteres y {datos} datos personales."
        ),
        "## Resumen",
        resumen(pruebas),
        (
            "- **Exhaustividad:** datos cubiertos por completo, con cualquier infotipo. Un dato no cubierto es una fuga.\n"
            "- **Tipo correcto:** de los cubiertos, los que tienen asignado su infotipo.\n"
            "- **Precisión:** detecciones que corresponden a un dato de ese infotipo.\n"
            "- **Negativos marcados:** textos que parecen datos personales, no lo son y se han detectado.\n"
            "- **Casos fallidos:** el modelo no dio una respuesta válida. Cuentan como nada detectado."
        ),
    ]
    if con_llm:
        partes += [
            "## Rendimiento del modelo",
            _rendimiento(pruebas),
            (
                f"Medido con {args.concurrencia} peticiones simultáneas como máximo. «No localizadas» son entidades que el "
                "modelo devuelve y no aparecen en el texto."
            ),
            "## Configuración propuesta",
        ]
        if mejor:
            partes.append(
                f"**{mejor.modelo}**, fragmentos de {mejor.tamano} caracteres con {mejor.solape} de solape, "
                f"combinado con las reglas con umbral {args.umbral}. Es la combinación sin fallos con mayor "
                "exhaustividad; los empates se resuelven por precisión y tiempo."
            )
        else:
            partes.append("Ninguna: todas las combinaciones tuvieron casos fallidos.")
    else:
        partes += [
            "## Modelo pendiente de evaluar",
            (
                "Esta ejecución solo incluye reglas. Faltan la comparación de modelos y la elección de fragmento. "
                "Las instrucciones están en `evaluacion/deteccion/README.md`."
            ),
        ]
    partes += [
        f"## Detalle por infotipo: {detalle.nombre}",
        _por_infotipo(detalle),
        (
            "Los objetivos son una propuesta pendiente de validar. Con pocos datos por infotipo, un solo fallo cambia "
            "mucho el porcentaje."
        ),
        "## Errores",
        _ejemplos("Datos no cubiertos", detalle.resultado.fugas),
        _ejemplos("Detecciones incorrectas", detalle.resultado.sobrantes),
    ]
    fallos = sorted({f"- {_config(p)}: {f}" for p in pruebas for f in p.fallidos or []})
    if fallos:
        partes += ["## Casos fallidos", "\n".join(fallos)]
    partes += [
        "## Límites de esta evaluación",
        (
            "- Las reglas y el corpus tienen el mismo origen, así que **los resultados de las reglas son optimistas**. "
            "Confirman que funcionan con los formatos previstos, no su acierto con documentos reales.\n"
            "- El corpus procede de cinco plantillas con pocos nombres, empresas y vías distintos.\n"
            "- Antes de fijar los objetivos conviene evaluar con documentos reales anotados, dentro de la red de la "
            "organización y sin guardarlos en el repositorio.\n"
            "- Se evalúa sobre texto limpio: los errores de OCR se miden aparte."
        ),
    ]
    return "\n\n".join(partes) + "\n"


def guardar_json(ruta: Path, pruebas) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(pruebas, default=vars, ensure_ascii=False, indent=2), encoding="utf-8")
