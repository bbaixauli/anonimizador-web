"""Prepara una instalación de prueba para la carga: activa la API, configura el modelo simulado y crea
`CARGA_PERSONAS` cuentas locales con un token cada una. Escribe los tokens, uno por línea.

    docker compose ... run --rm -T -e CARGA_PERSONAS=5 migrar python manage.py shell < evaluacion/carga/preparar.py

No lo ejecutes en una instalación real: crea cuentas y cambia la configuración.
"""

import os
from datetime import timedelta

from django.contrib.auth.models import Group
from django.utils import timezone

from api.models import Token
from parametros.valores import guardar
from trabajos.asistentes import privado_de
from usuarios.models import Usuario

guardar("api", {"activa": True})
guardar("modelo", {"deteccion": "simulado"})
usuarios = Group.objects.get_or_create(name="usuario")[0]
configuracion = {
    "procedimiento": "pseudonimizar",
    "modo": "tokenizar",
    "mascara": "asteriscos",
    "salida": {"modo_seguro": False, "capa_texto": False, "conservar_codigos": False},
    "coherente": True,
}
for i in range(1, int(os.environ.get("CARGA_PERSONAS", "5")) + 1):
    u, _ = Usuario.objects.get_or_create(username=f"carga-{i:03}")
    u.groups.add(usuarios)
    Token.objects.filter(propietario=u, nombre="carga").delete()
    _, valor = Token.crear(
        u,
        privado_de(u, {"infotipos": ["PERSONA", "DNI", "TELEFONO", "EMAIL"], "excepciones": []}),
        nombre="carga",
        caduca=timezone.now() + timedelta(days=1),
        configuracion=configuracion,
    )
    print(valor)
