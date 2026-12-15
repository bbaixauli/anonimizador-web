"""Presentaciones PowerPoint (.pptx). Se ejecuta en el proceso aislado.

El tratamiento común está en `motor.ofimatica`. Lo propio de PowerPoint:

- Se leen las diapositivas en su orden, cada una con sus notas, y después los patrones y los diseños, que
  también pueden tener texto (un pie con un nombre), y los gráficos y los SmartArt de las diapositivas.
- Se quitan las diapositivas ocultas, los comentarios y sus autores, las etiquetas con datos de cliente, la
  información de revisión, los vídeos, los sonidos y los objetos incrustados. A los gráficos se les quita la
  hoja de cálculo incrustada con sus datos: queda lo que se ve, con sus etiquetas tratadas.
- Las imágenes recortadas se recortan de verdad (`ofimatica`).
"""

from . import ofimatica
from .ooxml import Paquete, q

TIPOS_PRINCIPAL = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
)
CONSERVADAS = {
    "officeDocument",
    "presProps",
    "viewProps",
    "tableStyles",
    "theme",
    "themeOverride",
    "slide",
    "slideLayout",
    "slideMaster",
    "notesSlide",
    "notesMaster",
    "handoutMaster",
    "image",
    "font",
    "chart",
    "chartStyle",
    "chartColorStyle",
    "chartUserShapes",
    "diagramData",
    "diagramLayout",
    "diagramQuickStyle",
    "diagramColors",
    "diagramDrawing",
}
CON_TEXTO = ("notesSlide", "chart", "chartUserShapes", "diagramData", "diagramDrawing")
ATRIBUTOS = [
    ("p:cNvPr", "descr"),
    ("p:cNvPr", "title"),
    ("p:cNvPr", "name"),
    ("p:cSld", "name"),
    ("p14:section", "name"),
    ("dgm:cNvPr", "descr"),
    ("dgm:cNvPr", "name"),
]


def _destinos(paquete: Paquete, origen: str, clases) -> list[str]:
    return [
        r.destino
        for r in paquete.relaciones(origen)
        if r.clase in clases and not r.externa and r.destino in paquete.partes
    ]


def _diapositivas(paquete: Paquete) -> list[str]:
    principal = paquete.principal()
    relaciones = {r.id: r for r in paquete.relaciones(principal)}
    salida = []
    for sld in paquete.arbol(principal).iter(q("p:sldId")):
        r = relaciones.get(sld.get(q("r:id")))
        if r and not r.externa and r.destino in paquete.partes:
            salida.append(r.destino)
    return salida


def _contenido(paquete: Paquete) -> list[str]:
    principal = paquete.principal()
    partes = [principal]
    for diapositiva in _diapositivas(paquete):
        partes.append(diapositiva)
        for parte in _destinos(paquete, diapositiva, CON_TEXTO):
            partes += [parte, *_destinos(paquete, parte, ("chartUserShapes",))]
    for patron in _destinos(paquete, principal, ("slideMaster",)):
        partes += [patron, *_destinos(paquete, patron, ("slideLayout",))]
    partes += _destinos(paquete, principal, ("notesMaster", "handoutMaster"))
    return list(dict.fromkeys(partes))


def _limpiar(paquete: Paquete, avisos: set) -> None:
    """Quita las diapositivas ocultas, porque lo que no se ve en la presentación no debe quedar en el fichero, y
    las listas de datos de cliente."""
    principal = paquete.principal()
    for nombre in list(paquete.orden):
        if paquete.es_xml(nombre) and not nombre.endswith(".rels"):
            for e in list(paquete.arbol(nombre).iter(q("p:custDataLst"))):
                ofimatica.quitar(e)
    lista = paquete.arbol(principal).find(q("p:sldIdLst"))
    relaciones = {r.id: r for r in paquete.relaciones(principal)}
    for sld in list(lista if lista is not None else ()):
        r = relaciones.get(sld.get(q("r:id")))
        if not r or r.externa or r.destino not in paquete.partes:
            continue
        if paquete.arbol(r.destino).get("show") in ("0", "false"):
            avisos.add("diapositivas_ocultas")
            lista.remove(sld)
            paquete.quitar_relacion(principal, r.id)
            paquete.borrar(r.destino)


DIALECTO = ofimatica.Dialecto(
    nombre="PowerPoint",
    tipos_principal=TIPOS_PRINCIPAL,
    conservadas=CONSERVADAS,
    contenido=_contenido,
    parrafo="a:p",
    textos=("a:t",),
    separadores={"a:br": "\n"},
    atributos=ATRIBUTOS,
    contenedores=("p:pic", "p:graphicFrame", "p:sndAc", "p:audio", "p:video"),
    prohibidos=["p:custDataLst", "p:oleObj", "c:externalData"],
    sueltos=[("c:v", "c:strCache")],
    limpiar=_limpiar,
)


def preparar(datos: bytes) -> tuple[dict, bytes]:
    return ofimatica.preparar(datos, DIALECTO)


def analizar(datos: bytes) -> dict:
    return ofimatica.analizar(datos, DIALECTO, preparar)


def leer(datos: bytes) -> dict:
    return ofimatica.leer(datos, DIALECTO)


imagen = ofimatica.imagen


def escribir(datos: bytes, *, tramos: list[list], imagenes: dict[str, str]) -> tuple[dict, bytes]:
    return {}, ofimatica.escribir(datos, DIALECTO, tramos_=tramos, imagenes_=imagenes)


def textos(datos: bytes) -> dict:
    return ofimatica.textos(datos, DIALECTO)
