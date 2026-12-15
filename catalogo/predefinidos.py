"""Nombre y agrupación de los infotipos predefinidos tal como los ve la persona."""

from django.utils.translation import gettext_lazy as _

GRUPOS = [
    (_("Personas"), {"PERSONA": _("Nombres y apellidos"), "FECHA_NACIMIENTO": _("Fechas de nacimiento")}),
    (
        _("Contacto"),
        {
            "EMAIL": _("Correos electrónicos"),
            "TELEFONO": _("Teléfonos"),
            "DOMICILIO": _("Domicilios"),
            "CODIGO_POSTAL": _("Códigos postales"),
            "LUGAR": _("Municipios y otros lugares"),
        },
    ),
    (
        _("Documentos oficiales"),
        {
            "DNI": _("DNI"),
            "NIE": _("NIE"),
            "CIF": _("CIF de empresas y entidades"),
            "PASAPORTE": _("Pasaportes"),
            "NSS": _("Números de la Seguridad Social"),
        },
    ),
    (
        _("Datos bancarios"),
        {"IBAN": _("IBAN"), "CCC": _("Cuentas sin IBAN"), "TARJETA": _("Tarjetas de pago")},
    ),
    (
        _("Administración y sectores"),
        {
            "EXPEDIENTE": _("Expedientes"),
            "EMPLEADO": _("Códigos de empleado"),
            "HISTORIA_CLINICA": _("Historias clínicas"),
            "MATRICULA": _("Matrículas de vehículos"),
            "CSV": _("Códigos seguros de verificación"),
        },
    ),
    (
        _("Otros"),
        {"ORGANIZACION": _("Empresas"), "URL": _("Direcciones web"), "FECHA": _("Otras fechas")},
    ),
]
NOMBRES = {codigo: nombre for _grupo, infotipos in GRUPOS for codigo, nombre in infotipos.items()}
