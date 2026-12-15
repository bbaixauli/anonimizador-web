import logging
import os
import time
import uuid
from datetime import timedelta

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model
from django.utils import timezone

from auditoria.models import Registro
from trabajos.models import Consumo, Contenido, Correspondencias, Documento, Trabajo
from trabajos.tareas import caducar_correspondencias, caducar_trabajos, limpiar_temporales

T = Contenido.Tipo
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def ana():
    return get_user_model().objects.create(username="ana")


def terminado(usuario, horas=-1, tabla_dias=None, estado="terminado") -> Trabajo:
    """Trabajo terminado que caduca dentro de `horas` (negativo: ya ha caducado)."""
    t = Trabajo.objects.create(
        propietario=usuario, tipo="texto", estado=estado, caduca=timezone.now() + timedelta(hours=horas)
    )
    t.guardar_privado({"infotipos": {}, "excepciones": [{"termino": "Ana"}]})
    d = Documento.objects.create(trabajo=t, estado="terminado")
    d.guardar(T.RESULTADO, "resultado")
    if tabla_dias is not None:
        Correspondencias.objects.create(
            trabajo=t, datos=b"x", caduca=timezone.now() + timedelta(days=tabla_dias)
        )
    return t


def test_caducan_los_resultados_y_los_borradores(ana):
    viejo, vigente = terminado(ana), terminado(ana, horas=5)
    borrador = Trabajo.objects.create(
        propietario=ana, tipo="texto", caduca=timezone.now() - timedelta(minutes=1)
    )
    Documento.objects.create(trabajo=borrador, estado="en_cola").guardar(T.ORIGINAL, "original")
    cancelado = terminado(ana, estado="cancelado")
    caducar_trabajos()
    assert list(Trabajo.objects.all()) == [vigente]
    assert not Trabajo.objects.filter(pk__in=[viejo.pk, borrador.pk, cancelado.pk]).exists()
    assert Contenido.objects.count() == 1
    r = Registro.objects.get(operacion="caducar_trabajos")
    assert (r.resultado, r.detalle) == ("correcto", {"registros": 3})


def test_la_tabla_vigente_mantiene_el_trabajo_vacio(ana):
    t = terminado(ana, tabla_dias=30)
    caducar_trabajos()
    t.refresh_from_db()
    assert t.estado == "caducado" and t.privado is None and not Contenido.objects.exists()
    assert Correspondencias.objects.filter(trabajo=t).exists()
    caducar_trabajos()  # no cambia nada mientras la tabla siga vigente
    assert Trabajo.objects.filter(pk=t.pk).exists()
    Correspondencias.objects.filter(trabajo=t).update(caduca=timezone.now() - timedelta(minutes=1))
    caducar_correspondencias()
    caducar_trabajos()
    assert not Trabajo.objects.filter(pk=t.pk).exists()


@pytest.mark.usefixtures("ldap_de_prueba")
def test_el_trabajo_caducado_ya_no_muestra_nada(client):
    entrar(client, "gestor")
    t = terminado(get_user_model().objects.get(username="gestor"), tabla_dias=30)
    caducar_trabajos()
    html = client.get(f"/trabajos/{t.pk}/").content.decode()
    assert "El resultado ha caducado y se ha borrado." in html and "Descargar" in html  # la tabla, sí
    assert client.get(f"/trabajos/{t.pk}/resultado/").status_code == 404
    assert "Caducado" in client.get("/trabajos/?estado=caducados").content.decode()


@pytest.mark.usefixtures("ldap_de_prueba")
def test_borrado_manual(client):
    entrar(client, "gestor")
    yo = get_user_model().objects.get(username="gestor")
    t = terminado(yo, horas=10, tabla_dias=30)
    assert "¿Borrar el trabajo?" in client.get(f"/trabajos/{t.pk}/borrar/").content.decode()
    assert client.post(f"/trabajos/{t.pk}/borrar/")["Location"] == "/trabajos/"
    assert (
        not Trabajo.objects.exists()
        and not Correspondencias.objects.exists()
        and not Contenido.objects.exists()
    )
    r = Registro.objects.get(operacion="borrar_trabajo")
    assert r.trabajo == t.pk and r.usuario == "gestor"
    activo = Trabajo.objects.create(propietario=yo, tipo="texto", estado="en_proceso")
    assert client.post(f"/trabajos/{activo.pk}/borrar/")["Location"] == f"/trabajos/{activo.pk}/"
    assert Trabajo.objects.filter(pk=activo.pk).exists()
    ajeno = terminado(get_user_model().objects.create(username="otro"), horas=10)
    assert client.post(f"/trabajos/{ajeno.pk}/borrar/").status_code == 404


def test_limpieza_de_temporales(ana, settings, tmp_path):
    settings.FILE_UPLOAD_TEMP_DIR = str(tmp_path)
    t = terminado(ana, horas=10)
    t.documentos.get().guardar(T.ORIGINAL, "quedó tras un corte")
    en_curso = Trabajo.objects.create(propietario=ana, tipo="texto", estado="en_proceso")
    Documento.objects.create(trabajo=en_curso, estado="en_proceso").guardar(T.ORIGINAL, "en uso")
    huerfana = Consumo.objects.create(usuario=ana, trabajo=uuid.uuid4(), documento=uuid.uuid4())
    Consumo.objects.filter(pk=huerfana.pk).update(fecha=timezone.now() - timedelta(days=2))
    viejo, nuevo, otro = tmp_path / "tmpab.upload.pdf", tmp_path / "tmpcd.upload.pdf", tmp_path / "otro.pdf"
    for f in (viejo, nuevo, otro):
        f.write_bytes(b"%PDF-")
    antes = time.time() - 7200
    os.utime(viejo, (antes, antes))
    os.utime(otro, (antes, antes))
    limpiar_temporales()
    assert list(Contenido.objects.filter(tipo=T.ORIGINAL).values_list("documento__trabajo", flat=True)) == [
        en_curso.pk
    ]
    huerfana.refresh_from_db()
    assert huerfana.estado == "anulado"
    assert not viejo.exists() and nuevo.exists() and otro.exists()
    r = Registro.objects.get(operacion="limpiar_temporales")
    assert r.detalle == {"registros": 3}


def test_un_fallo_al_borrar_genera_una_alerta(ana, monkeypatch, caplog):
    terminado(ana)

    def fallar(self):
        raise RuntimeError("disco")

    monkeypatch.setattr(Trabajo, "caducar", fallar)
    with caplog.at_level(logging.ERROR):
        caducar_trabajos()
    assert "ALERTA" in caplog.text
    r = Registro.objects.get(operacion="caducar_trabajos")
    assert (r.resultado, r.detalle) == ("error", {"registros": 1, "motivo": "borrado_fallido"})
