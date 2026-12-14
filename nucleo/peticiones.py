from ipaddress import ip_address

from django.conf import settings


def direccion(request) -> str:
    """IP del cliente.

    Cada proxy añade al final de X-Forwarded-For la dirección de quien le llama. Solo son fiables las que han
    añadido los proxies propios: las anteriores las puede haber escrito el cliente.
    """
    if settings.PROXIES:
        saltos = request.headers.get("X-Forwarded-For", "").split(",")
        try:
            return str(ip_address(saltos[-settings.PROXIES].strip()))
        except (IndexError, ValueError):
            pass
    return request.META["REMOTE_ADDR"]
