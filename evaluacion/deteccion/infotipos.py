"""Descripción de cada infotipo para el LLM y objetivo mínimo de exhaustividad propuesto."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Infotipo:
    descripcion: str
    objetivo: float


INFOTIPOS = {
    "PERSONA": Infotipo(
        "nombre o apellidos de una persona física, incluido el tratamiento (D., Dña., Sr.)", 0.95
    ),
    "EMAIL": Infotipo("dirección de correo electrónico", 0.99),
    "TELEFONO": Infotipo("número de teléfono, con su prefijo si aparece", 0.98),
    "DOMICILIO": Infotipo("vía, número, piso y puerta; sin código postal ni municipio", 0.95),
    "CODIGO_POSTAL": Infotipo("código postal español de cinco cifras", 0.95),
    "DNI": Infotipo("DNI o NIF de una persona física", 0.99),
    "NIE": Infotipo("número de identidad de extranjero", 0.99),
    "CIF": Infotipo("CIF o NIF de una empresa o entidad", 0.99),
    "PASAPORTE": Infotipo("número de pasaporte", 0.98),
    "NSS": Infotipo("número de afiliación a la Seguridad Social", 0.99),
    "IBAN": Infotipo("cuenta bancaria en formato IBAN", 0.99),
    "CCC": Infotipo("cuenta bancaria española de veinte cifras, sin IBAN", 0.99),
    "TARJETA": Infotipo("número de tarjeta de crédito o débito", 0.99),
    "ORGANIZACION": Infotipo("nombre o razón social de una empresa concreta", 0.90),
    "URL": Infotipo("URL o dominio de internet", 0.98),
    "CSV": Infotipo("código seguro de verificación de un documento electrónico", 0.98),
    "FECHA_NACIMIENTO": Infotipo("fecha de nacimiento de una persona, solo la fecha", 0.95),
    "FECHA": Infotipo("cualquier otra fecha o marca temporal, salvo las de leyes y normas", 0.90),
    "LUGAR": Infotipo("municipio, provincia u otro lugar geográfico", 0.90),
    "EXPEDIENTE": Infotipo("número de expediente administrativo", 0.98),
    "EMPLEADO": Infotipo("código de empleado", 0.98),
    "HISTORIA_CLINICA": Infotipo("número de historia clínica", 0.98),
    "MATRICULA": Infotipo("matrícula de un vehículo", 0.98),
}

# Los que dependen del contexto; el resto tiene un formato reconocible mediante reglas.
CONTEXTUALES = ("PERSONA", "DOMICILIO", "ORGANIZACION", "FECHA_NACIMIENTO", "FECHA", "LUGAR")
