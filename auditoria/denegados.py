from django.core.exceptions import PermissionDenied

from .models import Operacion, Resultado
from .registro import registrar


class RegistrarDenegados:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, PermissionDenied):
            vista = request.resolver_match.url_name or "desconocida"
            registrar(Operacion.ACCESO_DENEGADO, Resultado.RECHAZADO, request=request, vista=vista)
