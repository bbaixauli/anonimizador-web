"""Proceso de un documento de Office (Word, PowerPoint, Excel): preparar, leer el texto y las imágenes, detectar, sustituir y verificar.

Las imágenes del documento se tratan como un escaneado, con el mismo proceso que una imagen suelta (#41): se
convierten en una página de PDF, se leen con OCR, se tachan en sus píxeles, se limpian, se rasterizan, se
vuelven a su formato sin metadatos y se verifican tal como se entregan. El texto se sustituye en el propio
documento, que conserva su formato.

Todo lo que abre el documento se ejecuta en el proceso aislado. Si algún paso falla, el documento no se
entrega.
"""

import base64
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from motor import verificacion
from motor.aislado import Limite, ejecutar
from motor.extraccion import Extraido, tachaduras
from motor.redaccion import ZONA

from . import consumo, graficos, restantes, tiempos
from .errores import ErrorProceso
from .formularios import OPCIONES_DE_SALIDA
from .lectura import leer_escaneadas
from .models import Contenido, Documento
from .procesadores import Salida
from .proceso import detectar, reglas_del_trabajo, transformar
from .revision import pendiente, pide_revision, revisado
from .verificacion import verificar_pdf

log = logging.getLogger(__name__)
SEPARADOR = "\n\n"


MODULOS = {"docx": "motor.word", "pptx": "motor.powerpoint", "xlsx": "motor.excel"}


def procesar_ofimatica(documento: Documento, avanzar: Callable[[int], None]) -> Salida:
    modulo = MODULOS[documento.formato]
    trabajo = documento.trabajo
    configuracion = trabajo.configuracion
    proceso, idiomas = configuracion["proceso"], configuracion["lectura"]["idiomas"]
    salida = OPCIONES_DE_SALIDA | configuracion.get("salida", {})
    conservar_codigos = salida["conservar_codigos"]

    def aislado(funcion: str, datos: bytes, fallo: str, **argumentos):
        try:
            with tiempos.fase(funcion.split(":")[-1]):
                return ejecutar(
                    funcion, datos, memoria_mb=proceso["memoria"], segundos=proceso["tiempo"], **argumentos
                )
        except Limite as e:
            raise ErrorProceso("documento_complejo" if e.motivo in ("memoria", "tiempo") else fallo) from None

    info, preparado = aislado(
        f"{modulo}:preparar", documento.abrir(Contenido.Tipo.ORIGINAL), "documento_no_valido"
    )
    leido = aislado(f"{modulo}:leer", preparado, "documento_no_valido")
    avanzar(10)

    # Cada imagen, como una página escaneada. Su texto va detrás del del documento.
    imagenes, avisos, uso_vision = [], list(info["avisos"]), []
    rev = revisado(documento)
    lecturas = rev.extra["imagenes"] if rev else {}
    for i, nombre in enumerate(leido["imagenes"]):
        meta, contenido = aislado(f"{modulo}:imagen", preparado, "documento_no_valido", nombre=nombre)
        _info, pdf = aislado("motor.imagenes:a_pdf", contenido, "documento_no_valido")
        if nombre in lecturas:
            extraido = Extraido(lecturas[nombre])
        else:
            extraido = Extraido(aislado("motor.extraccion:extraer", pdf, "documento_no_valido"))
            avisos_ocr, uso = leer_escaneadas(pdf, extraido, configuracion)
            avisos += avisos_ocr
            uso_vision.append(uso)
        imagenes.append({"nombre": nombre, "formato": meta["formato"], "pdf": pdf, "extraido": extraido})
        avanzar(10 + int(20 * (i + 1) / len(leido["imagenes"])))
    texto, desde = leido["texto"], []
    for img in imagenes:
        texto += SEPARADOR
        desde.append(len(texto))
        texto += img["extraido"].texto

    if rev:
        hallazgos, avisos, uso, descartados = rev.hallazgos, list(rev.avisos), rev.uso, rev.descartados
        zonas, ocultos = rev.zonas, rev.graficos
    else:
        hallazgos, avisos_deteccion, uso_deteccion = detectar(
            texto, trabajo, lambda parte: avanzar(30 + int(40 * parte))
        )
        avisos += avisos_deteccion
        # Firmas, logos y sellos: cada imagen, como una página escaneada. Su página es el número de la imagen.
        detectados = []
        for i, img in enumerate(imagenes):
            encontrados, avisos_graficos, uso_graficos = graficos.detectar(
                img["pdf"], {}, salida, configuracion, aislado
            )
            detectados += [g | {"pagina": i, "en": "imagen"} for g in encontrados]
            avisos += avisos_graficos
            uso_vision.append(uso_graficos)
        uso, descartados = consumo.de_uso(uso_deteccion, *uso_vision), []
        if pide_revision(documento):
            return pendiente(
                documento,
                texto=texto,
                hallazgos=hallazgos,
                avisos=avisos,
                uso=uso,
                imagenes={img["nombre"]: vars(img["extraido"]) for img in imagenes},
                graficos=detectados,
            )
        zonas, ocultos = graficos.zonas(detectados), len(detectados)
    transformado = transformar(texto, hallazgos, trabajo, documento)
    valores = list(dict.fromkeys(texto[h.inicio : h.fin] for h in hallazgos))
    sustitutos = [s for s in transformado.sustitutos if s and not set(s) <= {"█"}]
    verificados = [v for v in valores if v not in descartados]
    tipos = {texto[h.inicio : h.fin]: h.infotipo for h in hallazgos}

    # El texto del documento: cada dato, recortado a su parte si cruza el separador.
    fin_documento = len(leido["texto"])
    tramos = [
        [h.inicio, min(h.fin, fin_documento), s]
        for h, s in zip(hallazgos, transformado.sustitutos, strict=True)
        if h.inicio < fin_documento
    ]
    nuevas = {}
    for i, (img, inicio) in enumerate(zip(imagenes, desde, strict=True)):
        fin = inicio + len(img["extraido"].texto)
        locales = [
            replace(h, inicio=max(h.inicio, inicio) - inicio, fin=min(h.fin, fin) - inicio)
            for h in hallazgos
            if h.inicio < fin and inicio < h.fin
        ]
        nuevas[img["nombre"]] = base64.b64encode(
            _tratar_imagen(
                aislado,
                img,
                locales,
                [z[1:] for z in zonas if z[0] == i],
                valores,
                verificados,
                sustitutos,
                trabajo,
                descartados,
                conservar_codigos,
                idiomas,
                tipos,
            )
        ).decode()
    avanzar(80)

    info_escritura, resultado = aislado(
        f"{modulo}:escribir", preparado, "redaccion_fallo", tramos=tramos, imagenes=nuevas
    )
    avisos += info_escritura.get("avisos", [])
    avanzar(90)
    restos = aislado(f"{modulo}:textos", resultado, "verificacion_imposible")
    with tiempos.fase("verificar"):
        fugas = verificacion.comprobar(
            restos["lugares"],
            verificados,
            sustitutos=sustitutos,
            detectar=reglas_del_trabajo(trabajo, descartados),
            datos=True,
        )
    if restos["problemas"]:
        # Partes que la limpieza debía quitar: el fichero no está como se espera y no se entrega.
        log.warning(
            "la verificación del documento %s encuentra estos restos: %s", documento.pk, restos["problemas"]
        )
        raise ErrorProceso("verificacion_fallo")
    restantes.anotar(fugas, verificados, tipos, trabajo)
    if info.get("firmado"):
        avisos.append("firmado")
    if ocultos:
        avisos.append("graficos_ocultos")
    return Salida(
        {Contenido.Tipo.RESULTADO: resultado},
        dict(Counter(h.infotipo for h in hallazgos)),
        list(dict.fromkeys(avisos)),
        {"paginas": 1 + len(imagenes), "caracteres": len(texto)} | uso,
    )


def _tratar_imagen(aislado, img, hallazgos, zonas, valores, verificados, sustitutos, trabajo, descartados,
                   conservar_codigos, idiomas, tipos) -> bytes:  # fmt: skip
    """La imagen tachada, en su formato y sin metadatos, verificada tal como se entrega. `zonas`: las de las
    firmas, logos y sellos que se ocultan, en su página."""
    try:
        lista = tachaduras(img["extraido"], hallazgos, [""] * len(hallazgos))
    except ValueError:
        raise ErrorProceso("dato_sin_situar") from None
    lista += [{"zonas": [[0, *z, ZONA]], "sustituto": ""} for z in zonas]
    _informe, pdf = aislado("motor.redaccion:tachar", img["pdf"], "redaccion_fallo", tachaduras=lista)
    try:
        _limpieza, pdf = aislado(
            "motor.limpieza:limpiar",
            pdf,
            "limpieza_fallo",
            valores=valores,
            conservar_codigos=conservar_codigos,
            idiomas=idiomas,
        )
    except ErrorProceso as e:
        if e.codigo != "limpieza_fallo":  # se rasteriza igualmente: la limpieza no es imprescindible
            raise
    _raster, pdf = aislado("motor.rasterizar:rasterizar", pdf, "redaccion_fallo", capa_texto=False)
    _info, contenido = aislado("motor.imagenes:de_pdf", pdf, "redaccion_fallo", formato=img["formato"])
    _info, comprobado = aislado("motor.imagenes:a_pdf", contenido, "verificacion_imposible")
    verificar_pdf(comprobado, verificados, sustitutos, trabajo, descartados, tipos)
    return contenido
