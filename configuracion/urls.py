from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from nucleo import vistas
from parametros import vistas as parametros
from usuarios.formularios import FormularioAcceso

urlpatterns = [
    path("", vistas.inicio, name="inicio"),
    path("salud/", vistas.salud, name="salud"),
    path("accesibilidad/", vistas.accesibilidad, name="accesibilidad"),
    path(
        "acceso/",
        LoginView.as_view(
            template_name="usuarios/acceso.html",
            authentication_form=FormularioAcceso,
            redirect_authenticated_user=True,
        ),
        name="acceso",
    ),
    path("administracion/configuracion/", parametros.seccion, name="configuracion"),
    path("administracion/configuracion/<str:nombre>/", parametros.seccion, name="configuracion"),
    path("administracion/conexion/<str:servicio>/", parametros.conexion, name="conexion"),
    path("salir/", LogoutView.as_view(), name="salir"),
]
