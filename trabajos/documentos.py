"""Proceso de un PDF: preparar, extraer, leer lo escaneado, detectar, tachar, limpiar y verificar.

Todo lo que abre el PDF se ejecuta en el proceso aislado. Si algún paso falla, el documento no se entrega:
el error indica qué puede hacer quien lo envió.
"""

import logging
from collections import Counter
from collections.abc import Callable

from motor.aislado import Limite, ejecutar
from motor.extraccion import Extraido, tachaduras
from motor.formatos import FORMATOS
from motor.redaccion import ZONA

from . import consumo, graficos, tiempos
from .errores import ErrorProceso
from .ficheros import procesar_fichero_texto
from .formularios import OPCIONES_DE_SALIDA
from .lectura import leer_escaneadas
from .models import Contenido, Documento
from .ofimatica import procesar_ofimatica
from .procesadores import Salida
from .proceso import detectar, transformar
from .revision import pendiente, pide_revision, revisado
from .verificacion import verificar_pdf

log = logging.getLogger(__name__)


def opciones_de_salida(configuracion: dict) -> dict:
    """Las opciones elegidas, con el modo seguro forzado si la administración lo exige."""
    salida = OPCIONES_DE_SALIDA | configuracion.get("salida", {})
    if configuracion["proceso"].get("modo_seguro") == "obligatorio":
        salida["modo_seguro"] = True
    return salida


def procesar_documento(documento: Documento, avanzar: Callable[[int], None]) -> Salida:
    clase = FORMATOS[documento.formato].clase
    if clase == "texto":
        return procesar_fichero_texto(documento, avanzar)
    if clase == "ofimatica":
        return procesar_ofimatica(documento, avanzar)
    trabajo = documento.trabajo
    configuracion = trabajo.configuracion
    proceso, idiomas = configuracion["proceso"], configuracion["lectura"]["idiomas"]
    salida = opciones_de_salida(configuracion)
    imagen = clase == "imagen"
    if imagen:
        # Una imagen se trata siempre en modo seguro: el resultado se rehace desde los píxeles (motor.imagenes).
        salida |= {"modo_seguro": True, "capa_texto": False}

    def aislado(funcion: str, datos: bytes, fallo: str, **argumentos):
        try:
            with tiempos.fase(funcion.split(":")[-1]):
                return ejecutar(
                    funcion, datos, memoria_mb=proceso["memoria"], segundos=proceso["tiempo"], **argumentos
                )
        except Limite as e:
            raise ErrorProceso("documento_complejo" if e.motivo in ("memoria", "tiempo") else fallo) from None

    original = documento.abrir(Contenido.Tipo.ORIGINAL)
    if imagen:
        _info, original = aislado("motor.imagenes:a_pdf", original, "documento_no_valido")
    info, preparado = aislado("motor.redaccion:preparar", original, "documento_no_valido")
    del original
    avanzar(5)
    if rev := revisado(documento):
        # Ya revisado: se aplica lo decidido sin volver a leer ni a detectar. `preparar` da el mismo documento.
        extraido, hallazgos = Extraido(rev.extra["extraido"]), rev.hallazgos
        avisos, uso, descartados, dibujadas = list(rev.avisos), rev.uso, rev.descartados, rev.zonas
        ocultos = rev.graficos
    else:
        extraido = Extraido(aislado("motor.extraccion:extraer", preparado, "documento_no_valido"))
        avanzar(10)
        with tiempos.fase("lectura"):
            avisos, uso_vision = leer_escaneadas(preparado, extraido, configuracion)
        avanzar(30)
        hallazgos, avisos_deteccion, uso_deteccion = detectar(
            extraido.texto, trabajo, lambda parte: avanzar(30 + int(40 * parte))
        )
        avisos += avisos_deteccion
        detectados, avisos_graficos, uso_graficos = graficos.detectar(
            preparado, info, salida, configuracion, aislado
        )
        avisos += avisos_graficos
        uso, descartados = consumo.de_uso(uso_deteccion, uso_vision, uso_graficos), []
        if pide_revision(documento):
            return pendiente(
                documento,
                texto=extraido.texto,
                hallazgos=hallazgos,
                avisos=avisos,
                uso=uso,
                extraido=vars(extraido),
                graficos=detectados,
            )
        dibujadas, ocultos = graficos.zonas(detectados), len(detectados)
    transformado = transformar(extraido.texto, hallazgos, trabajo, documento)
    try:
        lista = tachaduras(extraido, hallazgos, transformado.sustitutos)
    except ValueError:
        raise ErrorProceso("dato_sin_situar") from None
    # Las zonas dibujadas al revisar y los gráficos que se ocultan: se elimina todo lo que hay debajo
    # (`motor.redaccion.tachar`).
    lista += [{"zonas": [[*z, ZONA]], "sustituto": ""} for z in dibujadas]
    informe, resultado = aislado("motor.redaccion:tachar", preparado, "redaccion_fallo", tachaduras=lista)
    avisos += informe["avisos"]
    avanzar(75)

    valores = list(dict.fromkeys(extraido.texto[h.inicio : h.fin] for h in hallazgos))
    try:
        _limpieza, resultado = aislado(
            "motor.limpieza:limpiar",
            resultado,
            "limpieza_fallo",
            valores=valores,
            conservar_codigos=salida["conservar_codigos"],
            idiomas=idiomas,
        )
    except ErrorProceso as e:
        # En modo seguro, la limpieza no es imprescindible: el resultado se rehace desde las imágenes.
        if not salida["modo_seguro"] or e.codigo != "limpieza_fallo":
            raise
        log.warning("falla la limpieza del documento %s; se sigue en modo seguro", documento.pk)
    if salida["modo_seguro"]:
        _raster, resultado = aislado(
            "motor.rasterizar:rasterizar", resultado, "redaccion_fallo", capa_texto=salida["capa_texto"]
        )
        if not imagen:
            avisos.append("modo_seguro_texto" if salida["capa_texto"] else "modo_seguro")
    avanzar(85)

    sustitutos = [s for s in transformado.sustitutos if s and not set(s) <= {"█"}]
    # Lo que se ha dejado a la vista en algún sitio al revisar no se busca como fuga en el resultado.
    valores = [v for v in valores if v not in descartados]
    tipos = {extraido.texto[h.inicio : h.fin]: h.infotipo for h in hallazgos}
    verificacion = verificar_pdf(resultado, valores, sustitutos, trabajo, descartados, tipos)
    log.info("verificación del documento %s: %s", documento.pk, verificacion)
    if imagen:
        # Se entrega en el formato original, rehecho con los píxeles verificados, y se vuelve a verificar tal
        # como se entrega.
        _info, resultado = aislado(
            "motor.imagenes:de_pdf", resultado, "redaccion_fallo", formato=documento.formato
        )
        _info, comprobado = aislado("motor.imagenes:a_pdf", resultado, "verificacion_imposible")
        verificar_pdf(comprobado, valores, sustitutos, trabajo, descartados, tipos)
    if info.get("firmado"):
        avisos.append("firmado")
    if ocultos:
        avisos.append("graficos_ocultos")
    return Salida(
        {Contenido.Tipo.RESULTADO: resultado},
        dict(Counter(h.infotipo for h in hallazgos)),
        list(dict.fromkeys(avisos)),
        {"paginas": len(extraido.paginas), "caracteres": len(extraido.texto)} | uso,
    )
