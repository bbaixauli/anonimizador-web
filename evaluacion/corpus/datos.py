"""Generación de datos ficticios con formato y dígitos de control correctos.

Los identificadores usan rangos reservados, inexistentes o muy improbables (DNI 99xxxxxx, entidad
bancaria 9999, matrículas de la serie Z, dominios example.*) para no señalar a personas reales.
"""

import random

LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"

NOMBRES_M = ["Antonio", "José Luis", "Íñigo", "Óscar", "Manuel", "Jordi", "Xabier", "Andrés", "Ramón", "Iago"]
NOMBRES_F = ["Begoña", "María José", "Núria", "Ainhoa", "Carmen", "Inés", "Uxía", "Mónica", "Rocío", "Lucía"]
APELLIDOS = [
    "García", "Núñez", "Etxeberria", "Puigdomènech", "Castiñeira", "de la Fuente", "Ibáñez", "Peña",
    "Rosell", "Vázquez", "Goikoetxea", "Del Río", "Sánchez-Mora", "Llorens", "Agüero", "Blanco",
]  # fmt: skip
VIAS = ["Calle", "C/", "Avenida", "Avda.", "Plaza", "Pza.", "Paseo", "Camino"]
NOMBRES_VIA = [
    "de los Tejos Altos",
    "del Molino Hundido",
    "Nogal Partido",
    "de las Tres Garzas",
    "Cantera Vieja",
]
LUGARES = [
    ("Albacete", "02"), ("Cáceres", "10"), ("A Coruña", "15"), ("San Sebastián", "20"), ("Lleida", "25"),
    ("Logroño", "26"), ("València", "46"), ("Valladolid", "47"), ("Ávila", "05"), ("Málaga", "29"),
]  # fmt: skip
EMPRESAS = [
    "Construcciones Garzalba, S.L.", "Suministros Norteazul, S.A.", "Talleres Hermanos Quintarrosa, S.L.U.",
    "Cooperativa Agraria Valdelirio, S. Coop.", "Grupo Trasmontera Servicios, S.A.U.",
]  # fmt: skip
MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]  # fmt: skip
_SIN_TILDES = str.maketrans("áéíóúüñçàèòÁÉÍÓÚÑ", "aeiouuncaeoAEIOUN")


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


class Datos:
    """Generador determinista: la misma semilla produce siempre los mismos datos."""

    def __init__(self, rng: random.Random):
        self.rng = rng

    def _digitos(self, n: int) -> str:
        return "".join(str(self.rng.randrange(10)) for _ in range(n))

    def _hex(self, n: int) -> str:
        return "".join(self.rng.choice("ABCDEF0123456789") for _ in range(n))

    # Identidad y contacto
    def persona(self) -> dict:
        femenino = self.rng.random() < 0.5
        nombre = self.rng.choice(NOMBRES_F if femenino else NOMBRES_M)
        ap1, ap2 = self.rng.sample(APELLIDOS, 2)
        return {
            "nombre": nombre,
            "apellidos": f"{ap1} {ap2}",
            "completo": f"{nombre} {ap1} {ap2}",
            "tratado": f"{self.rng.choice(['D.ª', 'Dña.'] if femenino else ['D.', 'Don'])} {nombre} {ap1} {ap2}",
            "corto": f"{'Sra.' if femenino else 'Sr.'} {ap1}",
            "invertido": f"{ap1} {ap2}, {nombre}".upper(),
        }

    def email(self, persona: dict) -> str:
        usuario = f"{persona['nombre']}.{persona['apellidos'].split()[-1]}".replace(" ", "").lower()
        return f"{usuario.translate(_SIN_TILDES)}@{self.rng.choice(['example.com', 'correo.example.org'])}"

    def telefono(self) -> str:
        # España no reserva numeración para ficción; se usan bloques 600 000 y 910 000.
        prefijo, resto = self.rng.choice(["600", "910"]), self._digitos(3)
        return self.rng.choice([f"{prefijo}000{resto}", f"{prefijo} 000 {resto}", f"+34 {prefijo} 000 {resto}",
                                f"{prefijo}-000-{resto}"])  # fmt: skip

    def direccion(self) -> str:
        via = f"{self.rng.choice(VIAS)} {self.rng.choice(NOMBRES_VIA)}"
        extra = self.rng.choice(
            ["", f", {self.rng.randint(1, 9)}.º {self.rng.choice('ABCD')}", ", bajo izda."]
        )
        return f"{via}, {self.rng.randint(1, 180)}{extra}"

    def lugar(self) -> tuple[str, str]:
        """Municipio y código postal de su provincia."""
        nombre, provincia = self.rng.choice(LUGARES)
        return nombre, f"{provincia}{self.rng.randint(1, 99):03d}"

    # Documentos oficiales
    def dni(self) -> str:
        n = 99_000_000 + self.rng.randrange(999_999)
        letra, puntos = letra_dni(n), f"{n:,}".replace(",", ".")
        return self.rng.choice(
            [f"{n}{letra}", f"{n}-{letra}", f"{puntos}-{letra}", f"{n} {letra}", f"{n}{letra.lower()}"]
        )

    def nie(self) -> str:
        n = 9_000_000 + self.rng.randrange(999_999)
        letra = letra_dni(int(f"2{n}"))
        return self.rng.choice([f"Z{n}{letra}", f"Z-{n}-{letra}"])

    def cif(self) -> str:
        letra, digitos = self.rng.choice("AB"), "00" + self._digitos(5)
        control = control_cif(letra, digitos)
        return self.rng.choice([f"{letra}{digitos}{control}", f"{letra}-{digitos}{control}"])

    def pasaporte(self) -> str:
        return f"ZZ{self.rng.choice('XYZ')}{self._digitos(6)}"

    def nss(self) -> str:
        provincia, numero = self.rng.choice(["28", "08", "46"]), "99999" + self._digitos(3)
        control = control_nss(provincia + numero)
        return self.rng.choice([f"{provincia}{numero}{control}", f"{provincia}/{numero}/{control}",
                                f"{provincia} {numero} {control}"])  # fmt: skip

    # Datos financieros
    def ccc(self) -> str:
        entidad, oficina, cuenta = "9999", self._digitos(4), self._digitos(10)
        control = control_ccc(entidad + oficina, cuenta)
        return self.rng.choice([f"{entidad}{oficina}{control}{cuenta}", f"{entidad} {oficina} {control} {cuenta}",
                                f"{entidad}-{oficina}-{control}-{cuenta}"])  # fmt: skip

    def iban(self) -> str:
        ccc = "".join(c for c in self.ccc() if c.isdigit())
        iban = f"ES{control_iban(ccc)}{ccc}"
        return self.rng.choice([iban, " ".join(iban[i : i + 4] for i in range(0, 24, 4))])

    def tarjeta(self) -> str:
        base = "400000" + self._digitos(9)
        numero = base + control_luhn(base)
        return self.rng.choice([numero, " ".join(numero[i : i + 4] for i in range(0, 16, 4))])

    # Organizaciones, web, fechas
    def empresa(self) -> str:
        return self.rng.choice(EMPRESAS)

    def url(self) -> str:
        return self.rng.choice(
            ["https://www.garzalba.example/contacto", "www.norteazul.example", "tramites.example.org"]
        )

    def csv(self) -> str:
        return "-".join(self._hex(4) for _ in range(4))

    def fecha(self, desde: int = 2023, hasta: int = 2025) -> str:
        d, m, a = self.rng.randint(1, 28), self.rng.randint(1, 12), self.rng.randint(desde, hasta)
        return self.rng.choice(
            [f"{d:02d}/{m:02d}/{a}", f"{d} de {MESES[m - 1]} de {a}", f"{d:02d}-{m:02d}-{a}"]
        )

    def fecha_nacimiento(self) -> str:
        return self.fecha(1945, 2004)

    def marca_temporal(self) -> str:
        r = self.rng
        return (f"{r.randint(2023, 2025)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"
                f"T{r.randint(7, 20):02d}:{r.randint(0, 59):02d}:{r.randint(0, 59):02d}")  # fmt: skip

    # Infotipos propios de ejemplo
    def expediente(self) -> str:
        return f"EXP/{self.rng.randint(2023, 2025)}/{self._digitos(6)}"

    def empleado(self) -> str:
        return f"EMP-{self._digitos(5)}"

    def historia_clinica(self) -> str:
        return f"NHC {self._digitos(8)}"

    def matricula(self) -> str:
        return f"{self._digitos(4)} Z{''.join(self.rng.choice('BCDFGHJKLMNPRSTVWXYZ') for _ in range(2))}"

    # Cifras que parecen identificadores pero tienen el control erróneo
    def falso_dni(self) -> str:
        n = 99_000_000 + self.rng.randrange(999_999)
        return f"{n}{letra_dni(n + 1)}"

    def falso_cif(self) -> str:
        digitos = "00" + self._digitos(5)
        return f"B{digitos}{(int(control_cif('B', digitos)) + 1) % 10}"

    def falso_nss(self) -> str:
        base = "2899999" + self._digitos(3)
        return f"{base}{(int(control_nss(base)) + 1) % 97:02d}"

    def falso_ccc(self) -> str:
        oficina, cuenta = self._digitos(4), self._digitos(10)
        control = (int(control_ccc("9999" + oficina, cuenta)) + 1) % 100
        return f"9999{oficina}{control:02d}{cuenta}"

    def falsa_tarjeta(self) -> str:
        base = "400000" + self._digitos(9)
        return f"{base}{(int(control_luhn(base)) + 1) % 10}"
