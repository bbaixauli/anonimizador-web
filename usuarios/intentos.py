"""Límite de intentos fallidos. También evita que se bloqueen las cuentas del directorio."""

import unicodedata

from django.conf import settings
from django.core.cache import cache
from django.utils.crypto import salted_hmac


class DemasiadosIntentos(Exception):
    pass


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
        totales = [self._sumar(self.usuario), self._sumar(self.direccion)]
        if totales[0] > settings.INTENTOS_POR_USUARIO or totales[1] > settings.INTENTOS_POR_DIRECCION:
            raise DemasiadosIntentos

    @staticmethod
    def _sumar(clave: str) -> int:
        cache.add(clave, 0, settings.ESPERA_INTENTOS)
        try:
            return cache.incr(clave)
        except ValueError:  # ha caducado entre las dos operaciones
            cache.set(clave, 1, settings.ESPERA_INTENTOS)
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
