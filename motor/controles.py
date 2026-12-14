"""Dígitos de control de los identificadores españoles."""

LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]  # fmt: skip


def letra_dni(numero: int) -> str:
    return LETRAS_DNI[numero % 23]


def control_cif(letra: str, digitos: str) -> str:
    pares = sum(int(d) for d in digitos[1::2])
    impares = sum(sum(divmod(2 * int(d), 10)) for d in digitos[0::2])
    control = (10 - (pares + impares) % 10) % 10
    return "JABCDEFGHI"[control] if letra in "KPQSNRW" else str(control)


def control_ccc(entidad_oficina: str, cuenta: str) -> str:
    pesos = (1, 2, 4, 8, 5, 10, 9, 7, 3, 6)

    def digito(cadena: str) -> str:
        resto = 11 - sum(int(d) * p for d, p in zip(cadena, pesos, strict=True)) % 11
        return {10: "1", 11: "0"}.get(resto, str(resto))

    return digito("00" + entidad_oficina) + digito(cuenta)


def control_iban(ccc: str) -> str:
    return f"{98 - int(ccc + '142800') % 97:02d}"


def control_nss(provincia_numero: str) -> str:
    return f"{int(provincia_numero) % 97:02d}"


def control_luhn(digitos: str) -> str:
    suma = sum(sum(divmod(2 * int(d), 10)) if i % 2 == 0 else int(d) for i, d in enumerate(reversed(digitos)))
    return str(-suma % 10)
