"""ZIP de un lote: los documentos que han superado la verificación y un informe por posición.

Se genera mientras se descarga, con un solo documento descifrado en memoria cada vez y sin escribir nada en el
disco. Los nombres son neutros (ver `motor.limpieza.nombre_de_salida`) y el informe no contiene nombres de
fichero ni datos: solo la posición de cada documento en el lote, su estado y el motivo si ha fallado. La tabla
de correspondencias nunca se incluye.
"""

import csv
import io
import zipfile
from collections.abc import Iterator

from django.utils import timezone
from django.utils.translation import gettext as _

from catalogo.predefinidos import NOMBRES
from motor.formatos import FORMATOS
from motor.limpieza import nombre_de_salida

from .models import Contenido, Documento, Trabajo

INFORME = "informe.csv"


class _Tubo(io.RawIOBase):
    """Destino del ZIP que va entregando lo escrito."""

    def __init__(self):
        self.trozos: list[bytes] = []
        self.posicion = 0

    def writable(self):
        return True

    def write(self, b):
        self.trozos.append(bytes(b))
        self.posicion += len(b)
        return len(b)

    def tell(self):
        return self.posicion

    def vaciar(self) -> bytes:
        datos, self.trozos = b"".join(self.trozos), []
        return datos


def informe(trabajo: Trabajo, nombres: dict[str, str]) -> bytes:
    """Una fila por documento, identificado por su posición. Con «;» y marca de orden para Excel en español."""
    salida = io.StringIO()
    filas = csv.writer(salida, delimiter=";")
    filas.writerow([_("Posición"), _("Estado"), _("Fichero en el ZIP"), _("Datos ocultados"), _("Detalle")])
    procedimiento = trabajo.configuracion.get("procedimiento", "")
    for d in trabajo.documentos.order_by("orden"):
        incluido = d.estado == Documento.Estado.TERMINADO
        datos = ", ".join(f"{nombres.get(i) or NOMBRES.get(i, i)}: {n}" for i, n in sorted(d.resumen.items()))
        detalle = " ".join(str(x) for x in ([d.mensaje_error] if d.error else []) + d.mensajes_avisos)
        filas.writerow(
            [
                d.orden,
                d.get_estado_display(),
                nombre_de_salida(d.orden, procedimiento, FORMATOS[d.formato].extension) if incluido else "",
                datos,
                detalle,
            ]
        )
    return salida.getvalue().encode("utf-8-sig")


def generar(trabajo: Trabajo, nombres: dict[str, str]) -> Iterator[bytes]:
    tubo = _Tubo()
    fecha = timezone.localtime().timetuple()[:6]
    procedimiento = trabajo.configuracion.get("procedimiento", "")
    with zipfile.ZipFile(tubo, "w", compression=zipfile.ZIP_STORED) as z:
        info = zipfile.ZipInfo(INFORME, fecha)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, informe(trabajo, nombres))
        yield tubo.vaciar()
        terminados = trabajo.documentos.filter(estado=Documento.Estado.TERMINADO).order_by("orden")
        for d in terminados.only("pk", "orden", "formato"):
            pdf = d.abrir(Contenido.Tipo.RESULTADO)
            if pdf is None:
                continue
            # Los PDF y las imágenes ya van comprimidos: se guardan tal cual. Los textos, no.
            info = zipfile.ZipInfo(
                nombre_de_salida(d.orden, procedimiento, FORMATOS[d.formato].extension), fecha
            )
            if FORMATOS[d.formato].clase == "texto":
                info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, pdf)
            del pdf
            yield tubo.vaciar()
    yield tubo.vaciar()
