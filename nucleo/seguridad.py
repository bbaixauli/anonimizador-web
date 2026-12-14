CSP = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def politica_de_contenido(get_response):
    """Impide ejecutar código o cargar recursos ajenos, y que el navegador conserve copias de las páginas."""

    def middleware(request):
        r = get_response(request)
        r.headers.setdefault("Content-Security-Policy", CSP)
        r.headers.setdefault("Cache-Control", "no-store")  # los ficheros estáticos ya traen el suyo
        return r

    return middleware
