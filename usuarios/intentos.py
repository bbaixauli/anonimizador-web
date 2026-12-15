"""Límite de intentos fallidos. También evita que se bloqueen las cuentas del directorio."""

import unicodedata

from django.core.cache import cache
from django.utils.crypto import salted_hmac

from parametros.valores import leer


class DemasiadosIntentos(Exception):
    def __init__(self, minutos: int):
        self.minutos = minutos


class Intento:
    """Se cuenta antes de comprobar la contraseña, para que no sirva enviar muchos a la vez."""

    def __init__(self, usuario: str, direccion: str):
        # El directorio puede ignorar mayúsculas y tildes: todas las variantes cuentan como la misma cuenta.
        base = unicodedata.normalize("NFKD", usuario).casefold()
        usuario = "".join(c for c in base if not unicodedata.combining(c) and not c.isspace())
        # En la caché no se guardan nombres ni direcciones.
        self.usuario, self.direccion = (
            f"intentos:{tipo}:{salted_hmac('intentos', valor, algorithm='sha256').hexdigest()}"
            for tipo, valor in (("usuario", usuario), ("direccion", direccion))
        )
        p = leer("seguridad")
        self.espera = p.espera_intentos * 60
        totales = [self._sumar(self.usuario), self._sumar(self.direccion)]
        if totales[0] > p.intentos_usuario or totales[1] > p.intentos_direccion:
            raise DemasiadosIntentos(p.espera_intentos)

    def _sumar(self, clave: str) -> int:
        cache.add(clave, 0, self.espera)
        try:
            return cache.incr(clave)
        except ValueError:  # ha caducado entre las dos operaciones
            cache.set(clave, 1, self.espera)
            return 1

    def correcto(self) -> None:
        """Las credenciales eran válidas: se olvidan los fallos de la cuenta."""
        cache.delete(self.usuario)
        self._restar(self.direccion)

    def anular(self) -> None:
        """No se han podido comprobar las credenciales."""
        self._restar(self.usuario)
        self._restar(self.direccion)

    @staticmethod
    def _restar(clave: str) -> None:
        try:
            cache.decr(clave)
        except ValueError:
            pass
