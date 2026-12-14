from django.urls import path

from nucleo import vistas

urlpatterns = [
    path("", vistas.inicio, name="inicio"),
    path("salud/", vistas.salud, name="salud"),
]
