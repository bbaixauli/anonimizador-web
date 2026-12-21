"""La página «Entorno del servidor» de la administración."""

import pytest
from ayuda_ldap import entrar
from django.test import Client

from parametros.entorno import avisos, bytes_de, servicios
from parametros.valores import guardar

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("ldap_de_prueba")]
URL = "/administracion/entorno/"


def textos() -> list[str]:
    return [a.texto for a in avisos()]


def test_solo_para_la_administracion(client):
    entrar(client, "usuario")
    assert client.get(URL).status_code == 403
    admin = Client()
    entrar(admin, "admin")
    html = admin.get(URL).content.decode()
    assert "Entorno del servidor" in html and 'href="/administracion/entorno/"' in html


def test_no_muestra_direcciones_ni_claves(client, settings):
    settings.LITELLM_BASE_URL = "https://litellm.secreto.interno/v1"
    settings.ALMACEN_S3_URL = "http://almacen.secreto.interno:9000"
    settings.EMAIL_HOST, settings.EMAIL_USE_TLS = "correo.secreto.interno", True
    settings.CLAMAV = "clamav.secreto.interno:3310"
    settings.TOKEN_SUPERVISION = "token-secreto"
    entrar(client, "admin")
    html = client.get(URL).content.decode()
    assert "secreto" not in html
    estados = {s.nombre: (s.configurado, s.estado) for s in servicios()}
    assert estados["Modelo de lenguaje (LiteLLM)"] == (True, "Conexión cifrada")
    assert estados["Almacenamiento de objetos"] == (True, "Conexión SIN cifrar")
    assert estados["Correo para los avisos"] == (True, "Conexión cifrada")
    assert estados["Antivirus"][0] and estados["Supervisión (/salud/servicios/ y /metricas/)"][0]


def test_avisos_del_correo(settings):
    settings.EMAIL_HOST, settings.URL_PUBLICA = "", ""
    guardar("avisos", {"activos": True, "remitente": "anonimizador@ejemplo.test"})
    assert (
        "Los avisos por correo están activados, pero no hay servidor de correo: no se envía ninguno."
        in textos()
    )
    assert any("falta la dirección pública" in t for t in textos())
    settings.EMAIL_HOST, settings.URL_PUBLICA = "correo", "https://anonimizador.ejemplo"
    assert not any("correo" in t for t in textos())


def test_aviso_si_un_lote_no_cabe_en_el_proxy(settings):
    settings.PETICION_MAXIMA = "5g"
    assert not any("PETICION_MAXIMA" in t for t in textos())  # 100 × 50 MB por defecto
    guardar("documentos", {"ficheros": 200})
    (aviso,) = [t for t in textos() if "PETICION_MAXIMA" in t]
    assert "10000 MB (200 documentos de 50 MB)" in aviso and "5g" in aviso
    settings.PETICION_MAXIMA = "0"  # sin límite en nginx
    assert not any("PETICION_MAXIMA" in t for t in textos())


def test_otros_avisos(settings, monkeypatch):
    settings.AUTH_LDAP_SERVER_URI, settings.AUTH_LDAP_START_TLS = "ldap://directorio", False
    settings.NIVEL_LOGS, settings.CLAMAV, settings.TOKEN_SUPERVISION = "DEBUG", "", ""
    settings.LITELLM_BASE_URL = "http://litellm/v1"
    monkeypatch.setenv("ACCESO_LOCAL", "1")
    niveles = {a.nivel for a in avisos()}
    assert niveles == {"error", "warning", "info"}
    t = " ".join(textos())
    for esperado in (
        "ldaps://",
        "ACCESO_LOCAL",
        "DEBUG",
        "No hay antivirus",
        "token de supervisión",
        "modelo de lenguaje",
    ):
        assert esperado in t


def test_tamanos_de_nginx():
    assert bytes_de("5g") == 5 * 1024**3
    assert bytes_de("500M") == 500 * 1024**2
    assert bytes_de("1024k") == 1024**2
    assert bytes_de("1000") == 1000
    assert bytes_de("0") is None
    assert bytes_de("mucho") is None
