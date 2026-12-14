from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from nucleo import vistas
from parametros import vistas as parametros
from trabajos import vistas as trabajos
from trabajos.asistentes import AsistenteTexto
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
    path("texto/", trabajos.usuario(AsistenteTexto.as_view()), {"paso": "contenido"}, name="texto"),
    path("texto/<uuid:pk>/<slug:paso>/", trabajos.usuario(AsistenteTexto.as_view()), name="texto"),
    path("trabajos/<uuid:pk>/", trabajos.detalle, name="trabajo"),
    path("trabajos/<uuid:pk>/resultado/", trabajos.descargar_texto, name="descargar_texto"),
    path("trabajos/<uuid:pk>/cancelar/", trabajos.cancelar, name="cancelar"),
    path("trabajos/<uuid:pk>/correspondencias/", trabajos.correspondencias, name="correspondencias"),
    path(
        "trabajos/<uuid:pk>/correspondencias/borrar/",
        trabajos.borrar_correspondencias,
        name="borrar_correspondencias",
    ),
    path("salir/", LogoutView.as_view(), name="salir"),
]
