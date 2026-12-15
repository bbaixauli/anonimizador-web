"""Puntos de partida para crear infotipos habituales en la Administración."""

from django.utils.translation import gettext_lazy as _

PLANTILLAS = {
    "expediente": {
        "nombre": _("Número de expediente"),
        "etiqueta": "EXP",
        "formatos": "EXP/####/######",
        "contexto": "expediente\nexpte.\nexp.",
        "ejemplos": "EXP/2025/000123",
    },
    "empleado": {
        "nombre": _("Código de empleado"),
        "etiqueta": "EMP",
        "formatos": "EMP-#####",
        "ejemplos": "EMP-01234",
    },
    "contribuyente": {
        "nombre": _("Número de contribuyente"),
        "etiqueta": "CONTR",
        "formatos": "########",
        "contexto": "contribuyente\nn.º de contribuyente\nreferencia tributaria",
        "ejemplos": "12345678",
    },
    "historia_clinica": {
        "nombre": _("Número de historia clínica"),
        "etiqueta": "NHC",
        "formatos": "NHC ########\n########",
        "contexto": "historia clínica\nNHC\nn.º de historia",
        "ejemplos": "NHC 12345678",
    },
    "colegiado": {
        "nombre": _("Número de colegiado"),
        "etiqueta": "COL",
        "formatos": "##/#####\n#########",
        "contexto": "colegiado\ncolegiada\nn.º de colegiado\ncolegio",
        "ejemplos": "28/12345",
    },
    "poliza": {
        "nombre": _("Número de póliza"),
        "etiqueta": "POL",
        "descripcion": _("número de una póliza de seguro"),
        "contexto": "póliza\npoliza",
        "formatos": "??????????",
    },
    "matricula": {
        "nombre": _("Matrícula de vehículo"),
        "etiqueta": "MAT",
        "formatos": "#### @@@\n####-@@@\n@@-####-@@",
        "ejemplos": "1234 BCD",
    },
}
