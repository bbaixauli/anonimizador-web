"""Permisos de cada rol, desde los grupos del LDAP de prueba hasta las vistas."""

import re

import ldap
import pytest
from ayuda_ldap import BASE, SIN_PERMISO, entrar
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import permission_required
from django.http import HttpResponse
from django.urls import path

from configuracion.urls import urlpatterns as propias
from usuarios.roles import PERMISOS, Permiso, Rol

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]

urlpatterns = [
    *propias,
    *(
        path(
            f"prueba/{p.name}/",
            permission_required(p, raise_exception=True)(lambda _: HttpResponse("dentro")),
        )
        for p in Permiso
    ),
]


def permitidos(client) -> set[Permiso]:
    estados = {p: client.get(f"/prueba/{p.name}/").status_code for p in Permiso}
    assert set(estados.values()) <= {200, 403}
    return {p for p, estado in estados.items() if estado == 200}


@pytest.mark.urls(__name__)
@pytest.mark.parametrize(
    ("usuario", "esperados"),
    [
        ("usuario", {Permiso.CREAR_TRABAJOS}),
        ("gestor", {Permiso.CREAR_TRABAJOS, Permiso.DESCARGAR_CORRESPONDENCIAS}),
        ("admin", {Permiso.ADMINISTRAR}),
        ("auditor", {Permiso.CONSULTAR_AUDITORIA}),
    ],
)
def test_permisos_por_rol(client, usuario, esperados):
    entrar(client, usuario)
    assert permitidos(client) == esperados
    html = client.get("/").content.decode()
    # Una tarjeta para un texto, un documento o un lote; las demás tareas, en una lista aparte.
    assert html.count('class="tarjeta-accion"') == (3 if Permiso.CREAR_TRABAJOS in esperados else 0)
    otras = re.split(r"<h2>(?:Otras tareas|Qué puedes hacer)</h2>", html)
    assert (otras[1].split("</ul>")[0].count("<li>") if len(otras) > 1 else 0) == len(
        esperados - {Permiso.CREAR_TRABAJOS}
    )


@pytest.mark.urls(__name__)
def test_sin_permiso_se_explica(client):
    entrar(client, "usuario")
    assert "No tienes permiso" in client.get("/prueba/ADMINISTRAR/").content.decode()


@pytest.mark.urls(__name__)
def test_un_grupo_puede_dar_varios_roles(client, settings):
    grupo = f"cn=anonimizador-administradores,ou=grupos,{BASE}"
    settings.AUTH_LDAP_GRUPOS_POR_ROL = {
        Rol.USUARIO: {grupo},
        Rol.ADMINISTRADOR: {f"cn=otro,ou=grupos,{BASE}", grupo},
    }
    entrar(client, "admin")
    assert permitidos(client) == {Permiso.CREAR_TRABAJOS, Permiso.ADMINISTRAR}


def test_el_permiso_de_correspondencias_no_da_acceso(client, settings):
    roles = settings.AUTH_LDAP_GRUPOS_POR_ROL
    settings.AUTH_LDAP_GRUPOS_POR_ROL = roles | {Rol.USUARIO: set()}
    assert SIN_PERMISO in entrar(client, "gestor").content.decode()


@pytest.mark.urls(__name__)
def test_un_grupo_con_el_mismo_nombre_en_otra_rama_no_da_el_rol(client, directorio):
    """Quien administre una parte del directorio no debe poder asignarse roles creando un grupo."""
    rama = f"ou=delegada,ou=grupos,{BASE}"
    falso = f"cn=anonimizador-administradores,{rama}"
    directorio.add_s(rama, [("objectClass", [b"organizationalUnit"]), ("ou", [b"delegada"])])
    try:
        directorio.add_s(
            falso,
            [
                ("objectClass", [b"groupOfNames"]),
                ("cn", [b"anonimizador-administradores"]),
                ("member", [directorio.persona.encode()]),
            ],
        )
        entrar(client, "temporal")
        assert permitidos(client) == {Permiso.CREAR_TRABAJOS}
    finally:
        for dn in (falso, rama):
            try:
                directorio.delete_s(dn)
            except ldap.NO_SUCH_OBJECT:
                pass


@pytest.mark.urls(__name__)
def test_al_perder_el_rol_se_pierde_el_permiso(client):
    entrar(client, "admin")
    get_user_model().objects.get().groups.clear()
    assert permitidos(client) == set()


def test_todos_los_roles_tienen_permisos_definidos():
    assert set(PERMISOS) == set(Rol)
    assert set.union(*PERMISOS.values()) == set(Permiso)
