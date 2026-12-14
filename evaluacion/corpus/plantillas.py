"""Plantillas de documentos administrativos ficticios.

Criterios de anotación (ver README.md): el tratamiento forma parte de la persona; domicilio, código
postal y municipio se anotan por separado; los organismos públicos y las fechas de normas son opcionales.
"""

from .datos import Datos
from .modelo import Documento, no, quiza, si

LEY = {"ley": quiza("FECHA", "1 de octubre", "fecha de una norma")}
RELLENO = (
    "El procedimiento se ha tramitado conforme a la Ley 39/2015, de {ley}, del Procedimiento Administrativo "
    "Común de las Administraciones Públicas, sin que se hayan presentado alegaciones en el plazo conferido."
)


def resolucion(id: str, g: Datos) -> Documento:
    d = Documento(id, "resolucion")
    ayto = quiza("ORGANIZACION", "Ayuntamiento de Valdelirio", "organismo público")
    a, b = g.persona(), g.persona()
    lugar, cp = g.lugar()
    exp, dni = g.expediente(), g.dni()
    d.titulo("RESOLUCIÓN DE CONCESIÓN DE SUBVENCIÓN")
    d.p("Expediente: {e}. Órgano: {o}.", e=si("EXPEDIENTE", exp), o=ayto)
    d.p(
        "Vista la solicitud presentada el {f} por {p}, con DNI {dni} y domicilio en {dir}, {cp} {loc}, en la que "
        "solicita una ayuda para la rehabilitación de su vivienda, y considerando los siguientes hechos:",
        f=si("FECHA", g.fecha()), p=si("PERSONA", a["tratado"]), dni=si("DNI", dni),
        dir=si("DOMICILIO", g.direccion()), cp=si("CODIGO_POSTAL", cp), loc=si("LUGAR", lugar),
    )  # fmt: skip
    d.p(
        "Primero. La obra fue ejecutada por {emp}, con CIF {cif}, según factura aportada por el {corto}. El "
        "presupuesto ascendió a {imp} euros y se instalaron {uds} unidades de aislamiento.",
        emp=si("ORGANIZACION", g.empresa()), cif=si("CIF", g.cif()), corto=si("PERSONA", a["corto"]),
        imp=no("CODIGO_POSTAL", str(g.rng.randint(10000, 49999)), "importe de cinco cifras"),
        uds=no("CODIGO_POSTAL", f"{g.rng.randint(1, 49):02d}120", "cantidad"),
    )  # fmt: skip
    d.p("Segundo. " + RELLENO, **LEY)
    d.p(
        "Tercero. La caldera instalada tiene el número de serie {s} y la pieza de repuesto es la {c}. La mezcla "
        "utilizada fue de {prop} y el programa de cálculo, la versión {ver}.",
        s=no("DNI", g.falso_dni(), "número de serie, letra de control errónea"),
        c=no("CIF", g.falso_cif(), "referencia de pieza, control erróneo"),
        prop=no("FECHA", "3/4", "proporción"), ver=no("FECHA", "12.10.24", "versión de programa"),
    )  # fmt: skip
    d.p("Relación de personas beneficiarias:")
    d.fila("Apellidos y nombre", "Documento", "Importe")
    d.fila("{p}", "{dni}", "3.200,00", p=si("PERSONA", a["invertido"]), dni=si("DNI", dni))
    d.fila("{p}", "{nie}", "1.850,50", p=si("PERSONA", b["invertido"]), nie=si("NIE", g.nie()))
    for _ in range(20):  # la relación continúa en la segunda página
        d.fila("{p}", "{dni}", "900,00", p=si("PERSONA", g.persona()["invertido"]), dni=si("DNI", g.dni()))
    for n in ("Cuarto", "Quinto", "Sexto"):
        d.p(f"{n}. " + RELLENO, **LEY)
    d.p(
        "Por todo ello, RESUELVO conceder la ayuda a {p}. Contra esta resolución, que pone fin a la {via}, puede "
        "interponerse recurso de reposición en el plazo de un mes.",
        p=si("PERSONA", a["completo"]), via=no("DOMICILIO", "vía administrativa", "expresión jurídica"),
    )  # fmt: skip
    d.p(
        "En {l}, a {f}. La secretaria, {p}.",
        l=si("LUGAR", lugar),
        f=si("FECHA", g.fecha()),
        p=si("PERSONA", b["tratado"]),
    )
    d.pie(
        "CSV: {csv}. Verificable en {url}. Firmado: {t}. Impreso modelo {m}.",
        csv=si("CSV", g.csv()), url=si("URL", g.url()), t=si("FECHA", g.marca_temporal()),
        m=no("CSV", "SUBV-2024-ANEX-0003", "código de impreso"),
    )  # fmt: skip
    return d


def solicitud(id: str, g: Datos) -> Documento:
    d = Documento(id, "solicitud")
    a = g.persona()
    lugar, cp = g.lugar()
    d.titulo("SOLICITUD GENERAL")
    d.p("Rellene el impreso de color {c}. El campo «{fn}» es obligatorio.",
        c=no("PERSONA", "Rosa", "color"),
        fn=no("FECHA_NACIMIENTO", "fecha de nacimiento", "nombre del campo, sin valor"))  # fmt: skip
    campos = [
        ("Nombre", si("PERSONA", a["nombre"])),
        ("Apellidos", si("PERSONA", a["apellidos"])),
        ("NIE", si("NIE", g.nie())),
        ("Pasaporte", si("PASAPORTE", g.pasaporte())),
        ("Fecha de nacimiento", si("FECHA_NACIMIENTO", g.fecha_nacimiento())),
        ("Domicilio", si("DOMICILIO", g.direccion())),
        ("Código postal", si("CODIGO_POSTAL", cp)),
        ("Municipio", si("LUGAR", lugar)),
        ("Teléfono", si("TELEFONO", g.telefono())),
        ("Correo electrónico", si("EMAIL", g.email(a))),
        ("Cuenta bancaria", si("CCC", g.ccc())),
        ("Matrícula del vehículo", si("MATRICULA", g.matricula())),
    ]
    for etiqueta, marca in campos:
        d.fila(etiqueta, "{v}", v=marca)
    d.p(
        "EXPONE: que su vehículo fue retirado el {f} en {dir} ({loc}) mientras asistía al premio {pr}. Comunica "
        "además que el contador marcaba {cont} pulsos y que adjunta el fichero {fich}.",
        f=si("FECHA", g.fecha()), dir=si("DOMICILIO", g.direccion()), loc=si("LUGAR", g.lugar()[0]),
        pr=no("PERSONA", "Cervantes", "nombre de un premio"),
        cont=no("TELEFONO", "600000412", "lectura de un contador"),
        fich=no("URL", "justificante.pdf", "nombre de fichero"),
    )  # fmt: skip
    d.p(
        "SOLICITA: la devolución de la tasa. Los bolígrafos se adquirieron a razón de {at}, la norma aplicada es "
        "la {iso} y el producto del catálogo, el {cat}.",
        at=no("EMAIL", "3 uds. @ 4,50 euros", "símbolo de precio unitario"),
        iso=no("PASAPORTE", "UNE139803", "norma técnica"),
        cat=no("NIE", "X1234567", "referencia de catálogo, sin letra de control"),
    )  # fmt: skip
    d.p(
        "En {l}, a {f}. Fdo.: {p}",
        l=si("LUGAR", lugar),
        f=si("FECHA", g.fecha()),
        p=si("PERSONA", a["completo"]),
    )
    return d


def nomina(id: str, g: Datos) -> Documento:
    d = Documento(id, "nomina")
    a = g.persona()
    d.titulo("RECIBO DE SALARIOS")
    d.fila("Empresa", "{v}", v=si("ORGANIZACION", g.empresa()))
    d.fila("CIF", "{v}", v=si("CIF", g.cif()))
    d.fila("Domicilio", "{v}", v=si("DOMICILIO", g.direccion()))
    d.fila("Trabajador/a", "{v}", v=si("PERSONA", a["invertido"]))
    d.fila("NIF", "{v}", v=si("DNI", g.dni()))
    d.fila("Afiliación S.S.", "{v}", v=si("NSS", g.nss()))
    d.fila("Código de empleado", "{v}", v=si("EMPLEADO", g.empleado()))
    d.fila("Antigüedad", "{v}", v=si("FECHA", g.fecha(2005, 2022)))
    d.fila("Concepto", "Devengos", "Deducciones")
    d.fila("Salario base", "1.612,40", "")
    d.fila("Complemento de destino", "318,75", "")
    d.fila("Contingencias comunes", "", "90,76")
    d.fila("IRPF", "", "251,05")
    d.p(
        "El importe líquido se abonará en la cuenta {iban}. Lote de impresión {lote}; seguimiento del envío {seg}; "
        "apunte contable {ap}. Formato de cuenta admitido: {ej}.",
        iban=si("IBAN", g.iban()),
        lote=no("NSS", g.falso_nss(), "número de lote, control erróneo"),
        seg=no("TARJETA", g.falsa_tarjeta(), "número de seguimiento, no cumple Luhn"),
        ap=no("CCC", g.falso_ccc(), "apunte contable, control erróneo"),
        ej=no("IBAN", "ES00 0000 0000 0000 0000 0000", "ejemplo de formato"),
    )  # fmt: skip
    d.p(
        "Recibí: {p}. Para consultas, escriba a {e} o llame al {t}.",
        p=si("PERSONA", a["completo"]), e=si("EMAIL", g.email(g.persona())), t=si("TELEFONO", g.telefono()),
    )  # fmt: skip
    return d


def contrato(id: str, g: Datos) -> Documento:
    d = Documento(id, "contrato")
    a, b = g.persona(), g.persona()
    emp, (lugar, cp) = g.empresa(), g.lugar()
    d.titulo("CONTRATO MENOR DE SERVICIOS")
    d.p("En {l}, a {f}.", l=si("LUGAR", lugar), f=si("FECHA", g.fecha()))
    d.p(
        "REUNIDOS. De una parte, {a}, con DNI {dni}, en representación del {o}. De otra, {b}, con pasaporte {pas}, "
        "en nombre de {emp}, con CIF {cif} y domicilio social en {dir}, {cp} {loc}.",
        a=si("PERSONA", a["tratado"]), dni=si("DNI", g.dni()),
        o=quiza("ORGANIZACION", "Ayuntamiento de Valdelirio", "organismo público"),
        b=si("PERSONA", b["tratado"]), pas=si("PASAPORTE", g.pasaporte()), emp=si("ORGANIZACION", emp),
        cif=si("CIF", g.cif()), dir=si("DOMICILIO", g.direccion()), cp=si("CODIGO_POSTAL", cp), loc=si("LUGAR", lugar),
    )  # fmt: skip
    d.p(
        "PRIMERA. {emp} prestará el servicio de mantenimiento. {gen} designará como responsable al {c}, localizable "
        "en el {t} y en {e}.",
        emp=si("ORGANIZACION", emp), gen=no("ORGANIZACION", "La empresa adjudicataria", "mención genérica"),
        c=si("PERSONA", b["corto"]), t=si("TELEFONO", g.telefono()), e=si("EMAIL", g.email(b)),
    )  # fmt: skip
    d.p(
        "SEGUNDA. El pago se realizará en la cuenta {iban}. Los gastos menores podrán abonarse con la tarjeta {tar}. "
        "La documentación técnica está disponible en {url}.",
        iban=si("IBAN", g.iban()), tar=si("TARJETA", g.tarjeta()), url=si("URL", g.url()),
    )  # fmt: skip
    d.p("TERCERA. El servicio de cafetería incluirá {t} y fruta de temporada.",
        t=no("LUGAR", "tarta de Santiago", "nombre de un postre"))  # fmt: skip
    for n in ("CUARTA", "QUINTA", "SEXTA", "SÉPTIMA"):
        d.p(f"{n}. " + RELLENO, **LEY)
    d.p("Firmado electrónicamente por {a} y {b} el {t}.", a=si("PERSONA", a["completo"]),
        b=si("PERSONA", b["completo"]), t=si("FECHA", g.marca_temporal()))  # fmt: skip
    d.pie("Código seguro de verificación: {csv}", csv=si("CSV", g.csv()))
    return d


def informe(id: str, g: Datos) -> Documento:
    d = Documento(id, "informe")
    a, medico, hija = g.persona(), g.persona(), g.persona()
    d.titulo("INFORME SOCIOSANITARIO")
    d.p(
        "Paciente: {p}. Historia clínica: {h}. Nacimiento: {n}. N.º de la Seguridad Social: {s}.",
        p=si("PERSONA", a["completo"]), h=si("HISTORIA_CLINICA", g.historia_clinica()),
        n=si("FECHA_NACIMIENTO", g.fecha_nacimiento()), s=si("NSS", g.nss()),
    )  # fmt: skip
    d.p(
        "Acude a consulta el {f} acompañada de {h}, con quien convive en {dir} ({loc}). {nom} refiere dificultad "
        "para caminar desde hace meses. Teléfono de contacto: {t}.",
        f=si("FECHA", g.fecha()), h=si("PERSONA", hija["completo"]), dir=si("DOMICILIO", g.direccion()),
        loc=si("LUGAR", g.lugar()[0]), nom=si("PERSONA", a["nombre"]), t=si("TELEFONO", g.telefono()),
    )  # fmt: skip
    d.p(
        "Se descarta enfermedad de {park} y se aplica la escala de {bar}, con una puntuación de 65. La tensión "
        "arterial es de {ta}. Se recomienda pasear por {calle} cercana al domicilio.",
        park=no("PERSONA", "Parkinson", "epónimo médico"), bar=no("PERSONA", "Barthel", "epónimo médico"),
        ta=no("FECHA", "12/8", "tensión arterial"), calle=no("DOMICILIO", "la calle peatonal", "mención genérica"),
    )  # fmt: skip
    d.p(
        "La familia trabajó para {emp} y percibe la prestación en la cuenta {ccc}.",
        emp=si("ORGANIZACION", g.empresa()), ccc=si("CCC", g.ccc()),
    )  # fmt: skip
    d.p(
        "Profesional responsable: {m}, {e}.",
        m=si("PERSONA", medico["tratado"]),
        e=si("EMAIL", g.email(medico)),
    )
    return d


TIPOS = {f.__name__: f for f in (resolucion, solicitud, nomina, contrato, informe)}
