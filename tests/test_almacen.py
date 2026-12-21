"""El contenido de los documentos en PostgreSQL o en un almacén de objetos (RustFS de compose.override.yaml)."""

import json
from datetime import timedelta

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.test import RequestFactory

from nucleo import estado
from nucleo.cifrado import ErrorCifrado
from trabajos import almacen, tareas
from trabajos.models import Contenido, Documento, ObjetoPorBorrar, Trabajo
from trabajos.procesadores import PROCESADORES, Salida
from trabajos.tareas import procesar

T = Contenido.Tipo
pytestmark = pytest.mark.django_db(transaction=True)
SECRETO = "Ana Ruiz Gil, DNI 12345678Z"


@pytest.fixture
def documento():
    t = Trabajo.objects.create(propietario=get_user_model().objects.create(username="ana"), tipo="texto")
    return Documento.objects.create(trabajo=t, orden=1)


@pytest.fixture
def sin_respuesta(settings, con_almacen):
    """Un almacén configurado que no responde: nada escucha en el puerto."""
    settings.ALMACEN_S3_URL = "http://127.0.0.1:9"


def objetos(s3) -> set[str]:
    return {o["Key"] for o in s3.cliente.list_objects_v2(Bucket=s3.bucket).get("Contents", [])}


def fila(documento, tipo=T.ORIGINAL) -> Contenido:
    return Contenido.objects.get(documento=documento, tipo=tipo)


@pytest.fixture
def sin_almacen(settings):
    settings.ALMACEN_S3_URL = ""  # aunque los tests se ejecuten con ALMACEN_S3_URL


def test_sin_almacen_se_guarda_en_la_base_de_datos(sin_almacen, documento):
    documento.guardar(T.ORIGINAL, SECRETO)
    c = fila(documento)
    assert c.clave is None and c.datos is not None and c.tamano == len(c.datos)
    assert SECRETO.encode() not in bytes(c.datos)
    assert documento.abrir(T.ORIGINAL) == SECRETO.encode()


def test_contenido_en_un_solo_sitio(documento):
    with pytest.raises(IntegrityError), transaction.atomic():
        Contenido.objects.create(documento=documento, tipo=T.ORIGINAL)
    with pytest.raises(IntegrityError), transaction.atomic():
        Contenido.objects.create(documento=documento, tipo=T.ORIGINAL, datos=b"x", clave="contenido/x")


def test_con_almacen_se_guarda_cifrado_en_un_objeto(con_almacen, documento):
    documento.guardar(T.ORIGINAL, SECRETO)
    c = fila(documento)
    assert c.datos is None and c.clave.startswith("contenido/")
    assert str(documento.pk) not in c.clave  # la clave no dice de qué documento es
    assert objetos(con_almacen) == {c.clave}
    guardado = con_almacen.leer(c.clave)
    assert SECRETO.encode() not in guardado and c.tamano == len(guardado)
    assert documento.abrir(T.ORIGINAL) == SECRETO.encode()
    assert documento.abrir(T.RESULTADO) is None


def test_guardar_de_nuevo_usa_otro_objeto_y_el_anterior_va_a_la_papelera(con_almacen, documento):
    documento.guardar(T.ORIGINAL, "uno")
    antes = fila(documento).clave
    documento.guardar(T.ORIGINAL, "dos")
    despues = fila(documento).clave
    assert antes != despues
    assert list(ObjetoPorBorrar.objects.values_list("clave", flat=True)) == [antes]
    assert almacen.vaciar_papelera() == (1, 0)
    assert objetos(con_almacen) == {despues} and not ObjetoPorBorrar.objects.exists()
    assert documento.abrir(T.ORIGINAL) == b"dos"


def test_cualquier_borrado_apunta_los_objetos(con_almacen, documento):
    for tipo in (T.ORIGINAL, T.RESULTADO, T.NOMBRE):
        documento.guardar(tipo, "x")
    claves = set(Contenido.objects.values_list("clave", flat=True))
    documento.borrar(T.ORIGINAL)
    Contenido.objects.filter(tipo=T.RESULTADO).delete()  # en bloque
    documento.trabajo.delete()  # en cascada
    assert set(ObjetoPorBorrar.objects.values_list("clave", flat=True)) == claves
    tareas.vaciar_papelera()
    assert objetos(con_almacen) == set() and not ObjetoPorBorrar.objects.exists()


def test_si_se_deshace_la_transaccion_el_objeto_sigue(con_almacen, documento):
    documento.guardar(T.ORIGINAL, SECRETO)
    with pytest.raises(RuntimeError), transaction.atomic():
        documento.trabajo.delete()
        raise RuntimeError
    assert not ObjetoPorBorrar.objects.exists()
    tareas.vaciar_papelera()
    assert documento.abrir(T.ORIGINAL) == SECRETO.encode()


def test_huerfanos(con_almacen, documento):
    documento.guardar(T.ORIGINAL, "usado")
    usado = fila(documento).clave
    with pytest.raises(RuntimeError), transaction.atomic():
        documento.guardar(T.RESULTADO, "subido, pero la fila no se llega a guardar")
        raise RuntimeError
    assert len(objetos(con_almacen)) == 2
    assert almacen.borrar_huerfanos() == 0  # demasiado recientes: podrían ser de una transacción en curso
    assert almacen.borrar_huerfanos(antiguedad=timedelta(0)) == 1
    assert objetos(con_almacen) == {usado}


def test_contenido_anterior_en_la_base_de_datos(settings, con_almacen, documento):
    url, settings.ALMACEN_S3_URL = settings.ALMACEN_S3_URL, ""
    documento.guardar(T.ORIGINAL, "en la base de datos")
    settings.ALMACEN_S3_URL = url
    assert documento.abrir(T.ORIGINAL) == b"en la base de datos"
    documento.borrar(T.ORIGINAL)
    assert not ObjetoPorBorrar.objects.exists()


def test_almacen_quitado_de_la_configuracion(settings, con_almacen, documento):
    documento.guardar(T.ORIGINAL, "x")
    settings.ALMACEN_S3_URL = ""
    with pytest.raises(almacen.ErrorAlmacen, match="ALMACEN_S3_URL"):
        documento.abrir(T.ORIGINAL)
    documento.borrar(T.ORIGINAL)
    assert almacen.vaciar_papelera() == (0, 1)  # se queda apuntado hasta que vuelva


def test_almacen_sin_respuesta(sin_respuesta, documento):
    with pytest.raises(almacen.ErrorAlmacen):
        documento.guardar(T.ORIGINAL, "x")
    assert not Contenido.objects.exists()
    ObjetoPorBorrar.objects.create(clave="contenido/pendiente")
    assert almacen.vaciar_papelera() == (0, 1)
    assert estado.componentes()["almacen"] is False


def test_no_se_puede_intercambiar_el_objeto_de_dos_documentos(con_almacen, documento):
    otro = Documento.objects.create(trabajo=documento.trabajo, orden=2)
    documento.guardar(T.ORIGINAL, "uno")
    otro.guardar(T.ORIGINAL, "otro")
    con_almacen.cliente.put_object(
        Bucket=con_almacen.bucket, Key=fila(documento).clave, Body=con_almacen.leer(fila(otro).clave)
    )
    with pytest.raises(ErrorCifrado):
        documento.abrir(T.ORIGINAL)


def test_objeto_perdido(con_almacen, documento):
    documento.guardar(T.ORIGINAL, "x")
    con_almacen.borrar([fila(documento).clave])
    with pytest.raises(almacen.ContenidoPerdido):
        documento.abrir(T.ORIGINAL)


@pytest.fixture
def enviado(documento, monkeypatch):
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: None)
    monkeypatch.setitem(PROCESADORES, "texto", lambda d, avanzar: Salida({T.RESULTADO: d.abrir(T.ORIGINAL)}))
    documento.guardar(T.ORIGINAL, "texto")
    documento.trabajo.enviar({})
    documento.refresh_from_db()
    return documento


def test_proceso_con_almacen(con_almacen, enviado):
    procesar(str(enviado.pk))
    enviado.refresh_from_db()
    assert enviado.estado == "terminado" and enviado.abrir(T.RESULTADO) == b"texto"
    tareas.vaciar_papelera()
    assert objetos(con_almacen) == {fila(enviado, T.RESULTADO).clave}  # el original ya no está


def test_proceso_con_el_almacen_sin_respuesta_se_reintenta(settings, con_almacen, enviado):
    settings.ALMACEN_S3_URL = "http://127.0.0.1:9"
    procesar(str(enviado.pk))
    enviado.refresh_from_db()
    assert (enviado.estado, enviado.intentos) == ("en_cola", 1)


def test_proceso_sin_el_original_falla(con_almacen, enviado):
    con_almacen.borrar([fila(enviado).clave])
    procesar(str(enviado.pk))
    enviado.refresh_from_db()
    assert (enviado.estado, enviado.error) == ("fallido", "contenido_perdido")


def test_paginas_y_api_cuando_el_almacen_falla():
    middleware = almacen.Fallos(lambda r: None)
    web, api = RequestFactory().get("/trabajos/"), RequestFactory().get("/api/v1/lotes/")
    web.user = api.user = get_user_model().objects.create(username="ana")
    r = middleware.process_exception(web, almacen.ErrorAlmacen("x"))
    assert r.status_code == 503 and r["Retry-After"] == "60"
    assert "no responde" in r.content.decode()
    r = middleware.process_exception(api, almacen.ErrorAlmacen("x"))
    assert r.status_code == 503 and json.loads(r.content)["error"]["codigo"] == "almacen_no_disponible"
    r = middleware.process_exception(api, almacen.ContenidoPerdido())
    assert r.status_code == 404 and json.loads(r.content)["error"]["codigo"] == "contenido_perdido"
    assert middleware.process_exception(web, ValueError()) is None


@pytest.mark.usefixtures("ldap_de_prueba")
def test_detalle_con_el_almacen_sin_respuesta(settings, client, con_almacen, enviado):
    procesar(str(enviado.pk))
    entrar(client, "usuario")
    Trabajo.objects.update(propietario=get_user_model().objects.get(username="usuario"))
    settings.ALMACEN_S3_URL = "http://127.0.0.1:9"
    assert client.get(f"/trabajos/{enviado.trabajo_id}/").status_code == 503


def test_preparar(con_almacen, capsys):
    call_command("preparar_almacen")
    assert "preparado" in capsys.readouterr().out
    regla = con_almacen.cliente.get_bucket_lifecycle_configuration(Bucket=con_almacen.bucket)["Rules"][0]
    assert regla["Expiration"]["Days"] == almacen.CADUCIDAD_DIAS
    assert estado.componentes()["almacen"] is True


@pytest.mark.parametrize(
    ("clave", "secreto", "motivo"),
    [("no-existe", "solo-desarrollo", "no conoce la clave"), ("desarrollo", "otro", "no es el secreto")],
)
def test_preparar_explica_una_cuenta_que_no_vale(con_almacen, settings, clave, secreto, motivo):
    settings.ALMACEN_S3_CLAVE, settings.ALMACEN_S3_SECRETO = clave, secreto
    with pytest.raises(CommandError) as e:
        call_command("preparar_almacen")
    assert motivo in str(e.value) and "rustfs-cuenta" in str(e.value)


def test_preparar_rechaza_el_versionado(bucket_de_prueba):
    s3 = almacen.S3(
        bucket_de_prueba.cliente.meta.endpoint_url,
        bucket_de_prueba.bucket + "-v",
        "desarrollo",
        "solo-desarrollo",
        "us-east-1",
    )
    s3.preparar()
    try:
        assert s3.problemas() == []
        s3.cliente.put_bucket_versioning(Bucket=s3.bucket, VersioningConfiguration={"Status": "Enabled"})
        assert s3.problemas() == ["versionado"]
    finally:
        s3.cliente.put_bucket_versioning(Bucket=s3.bucket, VersioningConfiguration={"Status": "Suspended"})
        for v in s3.cliente.list_object_versions(Bucket=s3.bucket).get("Versions", []):
            s3.cliente.delete_object(Bucket=s3.bucket, Key=v["Key"], VersionId=v["VersionId"])
        s3.cliente.delete_bucket(Bucket=s3.bucket)


def test_sin_almacen_preparar_no_hace_nada(sin_almacen, capsys):
    call_command("preparar_almacen")
    assert "base de datos" in capsys.readouterr().out
    assert "almacen" not in estado.componentes()


def test_metricas(con_almacen, documento):
    documento.guardar(T.ORIGINAL, "x")
    ObjetoPorBorrar.objects.create(clave="contenido/pendiente")
    texto = estado.metricas()
    tamano = fila(documento).tamano
    assert f'anonimizador_contenido_bytes{{sitio="almacen"}} {tamano}' in texto
    assert 'anonimizador_contenido_bytes{sitio="bd"} 0' in texto
    assert "anonimizador_almacen_por_borrar 1" in texto
