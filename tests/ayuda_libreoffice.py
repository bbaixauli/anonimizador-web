"""LibreOffice sin interfaz, para abrir los resultados de Office en una aplicación real y para crear documentos de
Office como los crea una aplicación real, no escritos a mano.

Los originales se escriben en ODF plano (un solo XML) y LibreOffice los guarda en el formato de Office.
"""

import shutil
import subprocess
from pathlib import Path

from ayuda_ooxml import CORREO, DNI, NOMBRE

SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")
FILTROS = {
    "docx": "docx:MS Word 2007 XML",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "xlsx": "xlsx:Calc MS Excel 2007 XML",
    "pdf": "pdf",
    "csv": "csv:Text - txt - csv (StarCalc):44,34,76,1",  # UTF-8, comas y comillas
}


# El idioma del perfil, para que las fechas y los números salgan igual en cualquier máquina.
CONFIGURACION = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Setup/L10N"><prop oor:name="ooSetupSystemLocale" oor:op="fuse"><value>es-ES</value>
</prop></item>
<item oor:path="/org.openoffice.Setup/L10N"><prop oor:name="ooLocale" oor:op="fuse"><value>es-ES</value></prop></item>
</oor:items>
"""


def preparar_perfil(perfil: Path) -> Path:
    (perfil / "user").mkdir(parents=True, exist_ok=True)
    (perfil / "user" / "registrymodifications.xcu").write_text(CONFIGURACION, encoding="utf-8")
    return perfil


def convertir(perfil: Path, carpeta: Path, ficheros: dict[str, bytes], formato: str) -> dict[str, bytes]:
    """Cada fichero, convertido a `formato` por LibreOffice. Falta en el resultado el que no ha podido abrir."""
    entrada, salida = carpeta / f"entrada-{formato}", carpeta / f"salida-{formato}"
    entrada.mkdir(exist_ok=True)
    salida.mkdir(exist_ok=True)
    # LibreOffice nombra cada salida como su entrada sin la extensión: se hace única con la extensión dentro.
    unicos = {nombre: f"{nombre.replace('.', '_')}.{nombre.rsplit('.', 1)[-1]}" for nombre in ficheros}
    for nombre, datos in ficheros.items():
        (entrada / unicos[nombre]).write_bytes(datos)
    subprocess.run(
        [
            SOFFICE,
            f"-env:UserInstallation={perfil.as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            FILTROS[formato],
            "--outdir",
            str(salida),
            *(str(entrada / unicos[n]) for n in ficheros),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    convertidos = {}
    for nombre in ficheros:
        destino = salida / f"{nombre.replace('.', '_')}.{formato}"
        if destino.exists():
            convertidos[nombre] = destino.read_bytes()
    return convertidos


ESPACIOS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
    'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
    'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
    'xmlns:number="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0" '
    'xmlns:of="urn:oasis:names:tc:opendocument:xmlns:of:1.2"'
)


def _documento(clase: str, meta: str, estilos: str, patrones: str, cuerpo: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document {ESPACIOS} office:version="1.3" '
        f'office:mimetype="application/vnd.oasis.opendocument.{clase}">'
        f"<office:meta>{meta}</office:meta><office:automatic-styles>{estilos}</office:automatic-styles>"
        f"<office:master-styles>{patrones}</office:master-styles><office:body>{cuerpo}</office:body>"
        "</office:document>"
    ).encode()


def _p(texto: str) -> str:
    return f"<text:p>{texto}</text:p>"


def _celda(texto: str, extra: str = "") -> str:
    return f'<table:table-cell office:value-type="string">{_p(texto)}{extra}</table:table-cell>'


def _nota(texto: str) -> str:
    return f"<office:annotation><dc:creator>{NOMBRE}</dc:creator>{_p(texto)}</office:annotation>"


AUTOR = f"<meta:initial-creator>{NOMBRE}</meta:initial-creator><dc:creator>{NOMBRE}</dc:creator>"


def texto_odf() -> bytes:
    """Con encabezado, control de cambios (un borrado), comentario, tabla y un nombre con dos formatos."""
    cambio = (
        '<text:tracked-changes><text:changed-region text:id="c1"><text:deletion><office:change-info>'
        f"<dc:creator>{NOMBRE}</dc:creator><dc:date>2026-01-01T00:00:00</dc:date></office:change-info>"
        f"{_p('Borrado: Juan Pérez Gil')}</text:deletion></text:changed-region></text:tracked-changes>"
    )
    cuerpo = (
        f"<office:text>{cambio}{_p(f'D. Juan Pérez Gil, con DNI {DNI}.')}"
        f"{_p(f'Contacto: {CORREO}' + _nota(f'Revisar el DNI {DNI}'))}"
        '<table:table table:name="Datos"><table:table-column table:number-columns-repeated="2"/>'
        f"<table:table-row>{_celda('Interesada')}{_celda(NOMBRE)}</table:table-row></table:table>"
        '<text:p>Firma: <text:span text:style-name="T1">Ana</text:span> Ruiz.</text:p>'
        '<text:p>Texto<text:change text:change-id="c1"/> final.</text:p></office:text>'
    )
    estilos = (
        '<style:style style:name="T1" style:family="text"><style:text-properties fo:font-weight="bold"/>'
        '</style:style><style:page-layout style:name="pm1"><style:page-layout-properties '
        'fo:page-width="21cm" fo:page-height="29.7cm"/><style:header-style/></style:page-layout>'
    )
    patrones = (
        '<style:master-page style:name="Standard" style:page-layout-name="pm1">'
        f"<style:header>{_p(f'Expediente de {NOMBRE}')}</style:header></style:master-page>"
    )
    return _documento("text", AUTOR, estilos, patrones, cuerpo)


def hoja_odf() -> bytes:
    """Con nombre de hoja, cabeceras, comentario, número, fecha, fórmula, fila y hoja ocultas y nombre definido."""
    fecha = (
        '<table:table-cell table:style-name="ce1" office:value-type="date" office:date-value="1980-03-15">'
        f"{_p('15/03/1980')}</table:table-cell>"
    )
    formula = (
        '<table:table-cell table:formula="of:=[.A2]&amp;&quot; (&quot;&amp;[.B2]&amp;&quot;)&quot;" '
        f'office:value-type="string" office:string-value="{NOMBRE} ({DNI})">{_p(f"{NOMBRE} ({DNI})")}'
        "</table:table-cell>"
    )
    cuerpo = (
        f'<office:spreadsheet><table:table table:name="Expediente {NOMBRE}">'
        f"<table:table-row>{''.join(_celda(c) for c in ('Nombre', 'DNI', 'Teléfono', 'Alta', 'Copia'))}"
        f"</table:table-row><table:table-row>{_celda(NOMBRE, _nota('Llamar a Juan Pérez Gil'))}{_celda(DNI)}"
        f'<table:table-cell office:value-type="float" office:value="612345678">{_p("612345678")}'
        f"</table:table-cell>{fecha}{formula}</table:table-row>"
        f'<table:table-row table:visibility="collapse">{_celda(f"Antes: {NOMBRE}")}</table:table-row>'
        '</table:table><table:table table:name="Oculta" table:style-name="ta2">'
        f"<table:table-row>{_celda(f'Juan Pérez Gil, {DNI}')}</table:table-row></table:table>"
        '<table:named-expressions><table:named-range table:name="Titular" '
        f"table:base-cell-address=\"$'Expediente {NOMBRE}'.$A$2\" "
        f"table:cell-range-address=\"$'Expediente {NOMBRE}'.$A$2\"/></table:named-expressions>"
        "</office:spreadsheet>"
    )
    estilos = (
        '<number:date-style style:name="N1"><number:day number:style="long"/><number:text>/</number:text>'
        '<number:month number:style="long"/><number:text>/</number:text><number:year number:style="long"/>'
        '</number:date-style><style:style style:name="ce1" style:family="table-cell" style:data-style-name="N1"/>'
        '<style:style style:name="ta2" style:family="table"><style:table-properties table:display="false"/>'
        "</style:style>"
    )
    return _documento("spreadsheet", AUTOR, estilos, "", cuerpo)


def presentacion_odf() -> bytes:
    """Con nombre de diapositiva, cuadro de texto, notas y una diapositiva oculta."""

    def cuadro(*parrafos: str) -> str:
        return (
            '<draw:frame svg:x="2cm" svg:y="2cm" svg:width="20cm" svg:height="3cm"><draw:text-box>'
            f"{''.join(_p(t) for t in parrafos)}</draw:text-box></draw:frame>"
        )

    notas = (
        '<presentation:notes><draw:frame presentation:class="notes" svg:x="2cm" svg:y="12cm" svg:width="17cm" '
        f'svg:height="10cm"><draw:text-box>{_p(f"Recordar llamar a {NOMBRE}")}</draw:text-box></draw:frame>'
        "</presentation:notes>"
    )
    cuerpo = (
        f'<office:presentation><draw:page draw:name="Caso {NOMBRE}" draw:master-page-name="Default">'
        f"{cuadro(f'D. Juan Pérez Gil, DNI {DNI}', f'Contacto: {CORREO}')}{notas}</draw:page>"
        '<draw:page draw:name="Oculta" draw:style-name="dp2" draw:master-page-name="Default">'
        f"{cuadro(f'Borrador: {NOMBRE}, {DNI}')}</draw:page></office:presentation>"
    )
    estilos = (
        '<style:style style:name="dp2" style:family="drawing-page"><style:drawing-page-properties '
        'presentation:visibility="hidden"/></style:style><style:page-layout style:name="PM1">'
        '<style:page-layout-properties fo:page-width="28cm" fo:page-height="15.75cm"/></style:page-layout>'
    )
    patrones = '<style:master-page style:name="Default" style:page-layout-name="PM1"/>'
    return _documento("presentation", AUTOR, estilos, patrones, cuerpo)
