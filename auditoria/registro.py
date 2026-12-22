import logging
import re

from nucleo.peticiones import direccion

from .models import Operacion, Registro, Resultado

# Lo que puede llevar el detalle. Añadir una clave exige comprobar que nunca contendrá textos, valores
# detectados ni nombres de fichero.
CLAVES = {
    "motivo",  # código fijo definido en la aplicación
    "vista",  # nombre interno de la página
    "parametros",  # claves de configuración modificadas
    "tipo",  # de trabajo
    "documentos",  # número
    "orden",  # número del documento dentro del trabajo
    "fallidos",  # número
    "errores",  # códigos de `trabajos.errores`
    "detecciones",  # número por infotipo
    "aplicadas",  # número de detecciones que se ocultan tras revisar
    "descartadas",  # número de detecciones descartadas al revisar
    "cambiadas",  # número de detecciones cuyo tipo se ha cambiado al revisar
    "anadidas",  # número de apariciones de datos añadidos a mano al revisar
    "dibujadas",  # número de zonas dibujadas a mano al revisar
    "graficos_ocultos",  # firmas, logos y sellos propuestos que se ocultan al revisar
    "graficos_dejados",  # los que se dejan a la vista
    "registros",  # número de registros afectados
    "hasta",  # fecha
    "amenaza",  # nombre de la firma del antivirus
    "limites",  # claves de los límites de uso superados
    "canal",  # «api» si la operación llega por la API; «oidc» si se entra con el proveedor de identidad
    "token",  # identificador del token de la API, nunca su valor
}
_CODIGO = re.compile(r"[\w.:-]{1,80}")

log = logging.getLogger(__name__)


def _comprobar(valor) -> bool:
    if valor is None or isinstance(valor, bool | int | float):
        return True
    if isinstance(valor, str):
        return bool(_CODIGO.fullmatch(valor))  # sin espacios: no cabe una frase
    if isinstance(valor, dict):
        return all(_comprobar(k) and isinstance(v, int) for k, v in valor.items())
    if isinstance(valor, list | tuple):
        return all(_comprobar(v) for v in valor)
    return False


def registrar(
    operacion: Operacion,
    resultado: Resultado = Resultado.CORRECTO,
    *,
    request=None,
    usuario: str = "",
    trabajo=None,
    **detalle,
) -> Registro:
    if request is not None and not usuario and request.user.is_authenticated:
        usuario = request.user.username
    for clave, valor in detalle.items():
        if clave not in CLAVES or not _comprobar(valor):
            # Sin el valor: este error puede acabar en el log.
            raise ValueError(f"la auditoría no admite el detalle «{clave}»")
    registro = Registro.objects.create(
        operacion=operacion,
        resultado=resultado,
        usuario=usuario,
        direccion=direccion(request) if request is not None else None,
        trabajo=trabajo,
        detalle=detalle,
    )
    if resultado != Resultado.CORRECTO:
        # Para poder avisar desde los logs. Sin el usuario ni la dirección: están en el registro.
        log.warning(
            "%s %s (registro %s)%s",
            Operacion(operacion).value,
            Resultado(resultado).value,
            registro.pk,
            "".join(f" {clave}={valor}" for clave, valor in detalle.items()),
        )
    return registro
