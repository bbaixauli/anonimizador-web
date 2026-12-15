"""Detector por reglas: patrón, dígito de control y contexto cercano.

Confianza: 0.95 con control válido o formato inequívoco, 0.7 por formato y contexto, 0.5 cuando el
contexto indica el infotipo pero el dígito de control es erróneo (posible errata).
"""

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass

from .controles import (
    LETRAS_DNI,
    MESES,
    control_ccc,
    control_cif,
    control_iban,
    control_luhn,
    control_nss,
)
from .deteccion import Cobertura, Deteccion, fusionar

ALTA, MEDIA, BAJA = 0.95, 0.7, 0.5
VENTANA = 45  # caracteres previos en los que se busca el contexto


def _limpio(v: str) -> str:
    return re.sub(r"[\W_]", "", v).upper()


def _digitos(v: str) -> str:
    return re.sub(r"\D", "", v)


def _dni(v: str) -> bool:
    v = _limpio(v)
    return LETRAS_DNI[int(v[:-1]) % 23] == v[-1]


def _nie(v: str) -> bool:
    v = _limpio(v)
    return LETRAS_DNI[int(str("XYZ".index(v[0])) + v[1:-1]) % 23] == v[-1]


def _cif(v: str) -> bool:
    v = _limpio(v)
    numero = control_cif("B", v[1:8])
    return v[8] in (numero, "JABCDEFGHI"[int(numero)])


def _nss(v: str) -> bool:
    d = _digitos(v)
    # Los números inferiores a diez millones se calculan sin sus ceros a la izquierda.
    base = d[:10] if int(d[2:10]) >= 10_000_000 else d[:2] + d[3:10]
    return control_nss(base) == d[10:]


def _ccc(v: str) -> bool:
    d = _digitos(v)
    return control_ccc(d[:8], d[10:]) == d[8:10]


def _iban(v: str) -> bool:
    d = _digitos(v)
    return int(d) != 0 and control_iban(d[2:]) == d[:2]


def _luhn(v: str) -> bool:
    d = _digitos(v)
    return 13 <= len(d) <= 19 and int(d) != 0 and control_luhn(d[:-1]) == d[-1]


@dataclass(frozen=True)
class Regla:
    infotipo: str
    patron: re.Pattern
    validar: Callable[[str], bool] | None = None
    contexto: re.Pattern | None = None
    sin_contexto: float | None = None  # confianza sin validador ni contexto; None: no se detecta


def _r(patron: str, banderas: int = 0) -> re.Pattern:
    return re.compile(rf"(?<!\w)(?:{patron})(?!\w)", banderas)


def _ctx(patron: str) -> re.Pattern:
    return re.compile(patron, re.IGNORECASE)


# Las repeticiones están acotadas: sin límite, un texto preparado puede bloquear el proceso durante minutos.
_PALABRA = r"[A-ZÁÉÍÓÚÜÑÇ][\w·'’-]{1,40}"
_NOMBRE = rf"{_PALABRA}(?:\s+(?:(?:de|del|la|las|los|y|i)\s+)*{_PALABRA}){{0,4}}"
# También en catalán y gallego.
_MES = "|".join(
    [
        *MESES,
        "setiembre",
        *["gener", "febrer", "març", "maig", "juny", "juliol", "agost", "setembre", "novembre", "desembre"],
        *["xaneiro", "febreiro", "maio", "xuño", "xullo", "setembro", "outubro", "novembro", "decembro"],
    ]
)
_FECHA = (
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?"
    r"|(?:0?[1-9]|[12]\d|3[01])([/.-])(?:0?[1-9]|1[0-2])\1(?:19|20)\d{2}"
    r"|(?:0?[1-9]|[12]\d|3[01])([/-])(?:0?[1-9]|1[0-2])\2\d{2}"
    rf"|(?:0?[1-9]|[12]\d|3[01]|1\.?[ºo]) (?:de |d['’])?(?:{_MES})(?:,? (?:de |del )?(?:19|20)\d{{2}})"
)

REGLAS = [
    Regla("EMAIL", _r(r"[\w.+-]{1,100}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}"), sin_contexto=ALTA),
    Regla("URL", re.compile(r"(?<![\w@])(?:https?://|www\.)[^\s<>\"»]*[^\s<>\"».,;:)]"), sin_contexto=ALTA),
    Regla(
        "URL",
        re.compile(r"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:es|com|org|net|eu|gob|cat|eus|gal|info|example)(?![\w.@-]*\w)"),
        sin_contexto=MEDIA,
    ),
    Regla("DNI", _r(r"\d{1,2}\.?\d{3}\.?\d{3}[ -]?[A-Za-z]"), _dni, _ctx(r"\b(?:dni|nif|documento)\b")),
    Regla("NIE", _r(r"[XYZxyz][ -]?\d\.?\d{3}\.?\d{3}[ -]?[A-Za-z]"), _nie, _ctx(r"\b(?:nie|nif)\b")),
    Regla("CIF", _r(r"[ABCDEFGHJNPQRSUVW][ -]?\d{2}\.?\d{3}\.?\d{2}[ -]?[0-9A-J]"), _cif, _ctx(r"\b(?:cif|nif)\b")),
    Regla("PASAPORTE", _r(r"[A-Z]{3}\d{6}"), contexto=_ctx(r"pasaporte")),
    Regla("NSS", _r(r"\d{2}[ ./-]?\d{8}[ ./-]?\d{2}"), _nss, _ctx(r"seguridad social|afiliaci[oó]n|\bnss\b|\bnaf\b|s\.\s?s\.")),
    Regla("IBAN", _r(r"ES\d{2}(?:[ .-]?\d{4}){5}", re.IGNORECASE), _iban, _ctx(r"\b(?:iban|cuenta)\b")),
    Regla("CCC", _r(r"\d{4}[ .-]?\d{4}[ .-]?\d{2}[ .-]?\d{10}"), _ccc, _ctx(r"\bcuenta\b|\bccc\b")),
    Regla("TARJETA", _r(r"\d(?:[ .-]?\d){12,18}"), _luhn, _ctx(r"\btarjeta\b|\bvisa\b|mastercard")),
    Regla("TELEFONO", _r(r"(?:(?:\+|00)34[ -]?)?[6-9]\d{2}(?:([ .-]?)\d{3}\1\d{3}|[ .-]?\d{2}[ .-]?\d{2}[ .-]?\d{2})|[89]\d[ .-]\d{3}[ .-]\d{2}[ .-]\d{2}"),
          contexto=_ctx(r"tel[eé]fono|\btel\b|\btfno\b|m[oó]vil|\bfax\b|ll[aá]m|localizable|contacto")),
    Regla("TELEFONO", re.compile(r"(?:\+|\b00)34[ .-]?[6-9]\d{2}(?:(?:[ .-]?\d{3}){2}|(?:[ .-]?\d{2}){3})(?!\w)"), sin_contexto=ALTA),
    Regla("CSV", _r(r"[0-9A-Za-z]{4,}(?:-[0-9A-Za-z]{4,})+|[0-9A-Za-z]{16,}"),
          contexto=_ctx(r"\bcsv\b|c[oó]digo seguro|verificaci[oó]n")),
    Regla("CODIGO_POSTAL", _r(r"(?:0[1-9]|[1-4]\d|5[0-2])\d{3}(?=[ ,(]+[A-ZÁÉÍÓÚ])"), sin_contexto=MEDIA),
    Regla("CODIGO_POSTAL", _r(r"(?:0[1-9]|[1-4]\d|5[0-2])\d{3}"), contexto=_ctx(r"c[oó]digo postal\W*$|\bc\.?\s?p\.?\W*$")),
    Regla("FECHA", _r(_FECHA, re.IGNORECASE), sin_contexto=ALTA),
    Regla("DOMICILIO", re.compile(
        rf"(?<!\w)(?:Calle|C/|Avenida|Avda\.|Av\.|Plaza|Pza\.|Paseo|P\.º|Camino|Carretera|Ctra\.|Ronda|Travesía)\s*"
        rf"(?:(?:de|del|la|las|los)\s+)*{_PALABRA}(?:\s+(?:(?:de|del|la|las|los)\s+)*{_PALABRA}){{0,4}}"
        r"(?:,?\s*(?:n\.?º\s*)?\d{1,4}(?!\d))"
        r"(?:,\s*(?:\d{1,2}\.?[ºª]\s*[A-Z](?!\w)|bajo(?:\s+(?:izda|dcha)\.?)?))?"), sin_contexto=MEDIA),
    Regla("PERSONA", re.compile(
        rf"(?<!\w)(?:D\.ª|D\.|Dña\.|D\.\s?ª|Don|Doña|Sr\.|Sra\.|Dr\.|Dra\.)\s+{_NOMBRE}"), sin_contexto=MEDIA),
    Regla("ORGANIZACION", re.compile(
        rf"(?<!\w){_PALABRA}(?:\s+(?:(?:de|del|la|las|los|y|e|&)\s+)*{_PALABRA}){{0,5}},?\s+"
        r"(?:S\.\s?L\.(?:\s?U\.)?|S\.\s?A\.(?:\s?U\.)?|S\.\s?Coop\.|SLU?|SAU?)(?!\w)"), sin_contexto=MEDIA),
    # Infotipos propios: equivalen a los que definiría la organización.
    Regla("EXPEDIENTE", _r(r"EXP[/-]\d{4}[/-]\d{3,8}"), sin_contexto=ALTA),
    Regla("EMPLEADO", _r(r"EMP-\d{5}"), sin_contexto=ALTA),
    Regla("HISTORIA_CLINICA", _r(r"NHC ?\d{6,10}"), sin_contexto=ALTA),
    Regla("MATRICULA", _r(r"\d{4}[ -]?[BCDFGHJKLMNPRSTVWXYZ]{3}"), sin_contexto=MEDIA),
]  # fmt: skip
_NACIMIENTO = _ctx(r"nacimiento|nacid[oa]")


# Sustituciones de un carácter por otro, para no mover las posiciones: espacios especiales, guiones
# tipográficos y saltos de línea, que pueden partir un número.
_EQUIVALENTES = str.maketrans(
    {c: " " for c in "\n\r\t\u00a0\u2002\u2003\u2007\u2009\u200a\u202f"}
    | {c: "-" for c in "\u00ad\u2010\u2011\u2012\u2013\u2014\u2212"}
)


def detectar(texto: str, umbral: float = BAJA, infotipos: Collection[str] | None = None) -> list[Deteccion]:
    """Datos con una confianza mínima. `infotipos` limita los que se devuelven, no los que se buscan: un IBAN
    que no interesa no debe aparecer como otro tipo de cuenta."""
    texto = texto.translate(_EQUIVALENTES)
    encontradas = []
    for regla in REGLAS:
        for m in regla.patron.finditer(texto):
            previo = texto[max(0, m.start() - VENTANA) : m.start()]
            hay_contexto = bool(regla.contexto and regla.contexto.search(previo))
            if regla.validar and regla.validar(m[0]):
                confianza = ALTA
            elif hay_contexto:
                confianza = BAJA if regla.validar else MEDIA
            else:
                confianza = regla.sin_contexto
            infotipo = regla.infotipo
            if infotipo == "FECHA" and _NACIMIENTO.search(previo):
                infotipo = "FECHA_NACIMIENTO"
            if confianza is not None and confianza >= umbral:
                encontradas.append(Deteccion(m.start(), m.end(), infotipo, confianza, "reglas"))
    # Un identificador validado prevalece sobre otro de menor confianza contenido en él.
    cubre = Cobertura(encontradas)
    utiles = [
        d
        for d in encontradas
        if not any(o.confianza > d.confianza and o.infotipo != d.infotipo for o in cubre.contienen(d))
    ]
    return fusionar([d for d in utiles if infotipos is None or d.infotipo in infotipos])
