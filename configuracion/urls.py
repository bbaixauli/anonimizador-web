from django.urls import path

from api import v1
from api import vistas as api
from auditoria import vistas as auditoria
from catalogo import vistas as catalogo
from nucleo import vistas
from parametros import vistas as parametros
from trabajos import vistas as trabajos
from trabajos.asistentes import AsistenteDocumento, AsistenteLote, AsistenteTexto
from usuarios import vistas as usuarios

GLOBAL = {"global_": True}

urlpatterns = [
    path("", vistas.inicio, name="inicio"),
    path("salud/", vistas.salud, name="salud"),
    path("salud/servicios/", vistas.servicios, name="servicios"),
    path("metricas/", vistas.metricas, name="metricas"),
    path("accesibilidad/", vistas.accesibilidad, name="accesibilidad"),
    path("ayuda/", vistas.ayuda, name="ayuda"),
    path("apariencia/tema.css", vistas.tema, name="tema"),
    path("apariencia/<slug:clave>", vistas.imagen, name="imagen"),
    path("acceso/", usuarios.Acceso.as_view(), name="acceso"),
    path("acceso/oidc/", usuarios.entrar_oidc, name="acceso_oidc"),
    path("acceso/oidc/vuelta/", usuarios.vuelta_oidc, name="acceso_oidc_vuelta"),
    path("acceso/oidc/cierre/", usuarios.cierre_oidc, name="acceso_oidc_cierre"),
    path("administracion/configuracion/", parametros.seccion, name="configuracion"),
    path("administracion/logos-permitidos/", parametros.logos_permitidos, name="logos_permitidos"),
    path("administracion/configuracion/<str:nombre>/", parametros.seccion, name="configuracion"),
    path("administracion/conexion/<str:servicio>/", parametros.conexion, name="conexion"),
    path("administracion/entorno/", parametros.entorno, name="entorno"),
    path("administracion/apariencia/<slug:clave>/", parametros.imagen, name="subir_imagen"),
    path("texto/", trabajos.usuario(AsistenteTexto.as_view()), {"paso": "contenido"}, name="texto"),
    path("texto/<uuid:pk>/<slug:paso>/", trabajos.usuario(AsistenteTexto.as_view()), name="texto"),
    path("documento/", trabajos.usuario(AsistenteDocumento.as_view()), {"paso": "fichero"}, name="documento"),
    path(
        "documento/<uuid:pk>/<slug:paso>/", trabajos.usuario(AsistenteDocumento.as_view()), name="documento"
    ),
    path("lote/", trabajos.usuario(AsistenteLote.as_view()), {"paso": "fichero"}, name="lote"),
    path("lote/<uuid:pk>/<slug:paso>/", trabajos.usuario(AsistenteLote.as_view()), name="lote"),
    path("trabajos/", trabajos.mis_trabajos, name="mis_trabajos"),
    path("api/", api.documentacion, name="api"),
    path("api/tokens/", api.tokens, name="tokens"),
    path("api/tokens/nuevo/", api.nuevo, name="nuevo_token"),
    path("api/tokens/<uuid:pk>/revocar/", api.revocar, name="revocar_token"),
    path("api/v1/openapi.json", api.openapi, name="openapi"),
    path("api/v1/lotes/", v1.lotes, name="api_lotes"),
    path("api/v1/lotes/<uuid:pk>/", v1.lote, name="api_lote"),
    path("api/v1/lotes/<uuid:pk>/zip/", v1.zip, name="api_zip"),
    path("auditoria/", auditoria.auditoria, name="auditoria"),
    path("auditoria/consumo/", auditoria.consumo, name="informe_consumo"),
    path("cuadro/", auditoria.cuadro, name="cuadro"),
    path("consumo/", trabajos.mi_consumo, name="consumo"),
    path("trabajos/<uuid:pk>/", trabajos.detalle, name="trabajo"),
    path("trabajos/<uuid:pk>/repetir/", trabajos.repetir, name="repetir"),
    path("trabajos/<uuid:pk>/zip/", trabajos.descargar_zip, name="descargar_zip"),
    path(
        "trabajos/<uuid:pk>/documentos/<int:orden>/",
        trabajos.descargar_documento,
        name="descargar_documento",
    ),
    path("trabajos/<uuid:pk>/resultado/", trabajos.descargar_texto, name="descargar_texto"),
    path("trabajos/<uuid:pk>/cancelar/", trabajos.cancelar, name="cancelar"),
    path("trabajos/<uuid:pk>/revisar/", trabajos.revisar, name="revisar"),
    path("trabajos/<uuid:pk>/revisar/<int:numero>.png", trabajos.pagina_revision, name="pagina_revision"),
    path(
        "trabajos/<uuid:pk>/revisar/<int:numero>.json", trabajos.palabras_revision, name="palabras_revision"
    ),
    path("trabajos/<uuid:pk>/borrar/", trabajos.borrar, name="borrar_trabajo"),
    path("trabajos/<uuid:pk>/correspondencias/", trabajos.correspondencias, name="correspondencias"),
    path(
        "trabajos/<uuid:pk>/correspondencias/borrar/",
        trabajos.borrar_correspondencias,
        name="borrar_correspondencias",
    ),
    path("tipos-de-dato/", catalogo.infotipos, name="infotipos"),
    path("tipos-de-dato/nuevo/", catalogo.infotipo, name="infotipo"),
    path("tipos-de-dato/<uuid:pk>/", catalogo.infotipo, name="infotipo"),
    path("tipos-de-dato/<uuid:pk>/borrar/", catalogo.borrar_infotipo, name="borrar_infotipo"),
    path("administracion/tipos-de-dato/", catalogo.infotipos, GLOBAL, name="infotipos_globales"),
    path("administracion/tipos-de-dato/nuevo/", catalogo.infotipo, GLOBAL, name="infotipo_globales"),
    path("administracion/tipos-de-dato/<uuid:pk>/", catalogo.infotipo, GLOBAL, name="infotipo_globales"),
    path(
        "administracion/tipos-de-dato/<uuid:pk>/borrar/",
        catalogo.borrar_infotipo,
        GLOBAL,
        name="borrar_infotipo_globales",
    ),
    path("excepciones/", catalogo.listas, name="listas"),
    path("excepciones/nueva/", catalogo.lista, name="lista"),
    path("excepciones/<uuid:pk>/", catalogo.lista, name="lista"),
    path("excepciones/<uuid:pk>/borrar/", catalogo.borrar_lista, name="borrar_lista"),
    path("administracion/excepciones/", catalogo.listas, GLOBAL, name="listas_globales"),
    path("administracion/excepciones/nueva/", catalogo.lista, GLOBAL, name="lista_globales"),
    path("administracion/excepciones/<uuid:pk>/", catalogo.lista, GLOBAL, name="lista_globales"),
    path(
        "administracion/excepciones/<uuid:pk>/borrar/",
        catalogo.borrar_lista,
        GLOBAL,
        name="borrar_lista_globales",
    ),
    path("perfiles/", catalogo.perfiles, name="perfiles"),
    path("perfiles/nuevo/", catalogo.perfil, name="perfil"),
    path("perfiles/por-defecto/", catalogo.perfil_por_defecto, name="perfil_por_defecto"),
    path("perfiles/<uuid:pk>/", catalogo.perfil, name="perfil"),
    path("perfiles/<uuid:pk>/borrar/", catalogo.borrar_perfil, name="borrar_perfil"),
    path("administracion/perfiles/", catalogo.perfiles, GLOBAL, name="perfiles_globales"),
    path("administracion/perfiles/nuevo/", catalogo.perfil, GLOBAL, name="perfil_globales"),
    path(
        "administracion/perfiles/por-defecto/",
        catalogo.perfil_por_defecto,
        GLOBAL,
        name="perfil_por_defecto_globales",
    ),
    path("administracion/perfiles/<uuid:pk>/", catalogo.perfil, GLOBAL, name="perfil_globales"),
    path(
        "administracion/perfiles/<uuid:pk>/borrar/",
        catalogo.borrar_perfil,
        GLOBAL,
        name="borrar_perfil_globales",
    ),
    path("salir/", usuarios.Salida.as_view(), name="salir"),
]
