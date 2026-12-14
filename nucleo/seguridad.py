CSP = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def politica_de_contenido(get_response):
    """Impide ejecutar código o cargar recursos que no sean de la propia aplicación."""

    def middleware(request):
        r = get_response(request)
        r.headers.setdefault("Content-Security-Policy", CSP)
        return r

    return middleware
