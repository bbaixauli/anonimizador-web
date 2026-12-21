from urllib.parse import urlsplit

from django.conf import settings


def _politica() -> str:
    # Al salir, el formulario lleva al proveedor de identidad para cerrar allí también la sesión.
    emisor = urlsplit(settings.OIDC_EMISOR) if settings.OIDC_EMISOR else None
    destinos = f" {emisor.scheme}://{emisor.netloc}" if emisor else ""
    return (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        f"form-action 'self'{destinos}; frame-ancestors 'none'"
    )


def politica_de_contenido(get_response):
    """Impide ejecutar código o cargar recursos ajenos, y que el navegador conserve copias de las páginas."""

    politica = _politica()

    def middleware(request):
        r = get_response(request)
        r.headers.setdefault("Content-Security-Policy", politica)
        r.headers.setdefault("Cache-Control", "no-store")  # los ficheros estáticos ya traen el suyo
        return r

    return middleware
