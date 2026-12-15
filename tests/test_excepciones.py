import re

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile

from auditoria.models import Registro
from catalogo.importar import depurar, genericos, leer_fichero
from catalogo.models import ListaExcepciones
from motor.deteccion import Deteccion
from motor.llm import Uso
from trabajos import modelo
from trabajos.models import Trabajo
from trabajos.tareas import procesar

pytestmark = pytest.mark.django_db(transaction=True)
LISTA = {
    "nombre": "Organismos",
    "terminos": "Ayuntamiento de Ávila\nMinisterio de Hacienda",
    "completa": "on",
}


@pytest.fixture
def usuario(client, ldap_de_prueba):
    entrar(client, "usuario")
    return get_user_model().objects.get(username="usuario")


def mensajes(respuesta) -> str:
    return " ".join(str(m) for m in respuesta.context["messages"])


# --- Importación


def test_leer_texto_y_csv():
    assert leer_fichero(b"uno\r\ndos\n", "a.txt") == ["uno", "dos"]
    csv = 'Término;Notas\nÁvila;x\n;\n"Pérez; Juan";y\n'.encode("cp1252")
    assert leer_fichero(csv, "a.CSV") == ["Ávila", "", "Pérez; Juan"]
    assert leer_fichero("﻿uno,dos\ntres,cuatro".encode(), "b.csv") == ["uno", "tres"]


def test_depurar_informa_de_duplicados_y_errores():
    informe = depurar(
        ["Ávila", "AVILA", "  ávila ", "", "...", "x" * 201, "Hacienda"], existentes=["hacienda"]
    )
    assert informe.terminos == ["Ávila"]
    assert informe.duplicados == 3
    assert [re.sub(r"\D", "", e)[:1] for e in informe.errores] == ["5", "6"]


def test_terminos_genericos():
    assert genericos(["Calle", "Juan", "IES", "Ayuntamiento de Ávila", "Ministerio"], completa=True) == [
        "Calle",
        "Juan",
        "IES",
    ]
    assert genericos(["Gómez", "Ministerio"], completa=False) == ["Gómez"]


# --- Páginas


def test_crear_importar_y_avisar(client, usuario):
    Registro.objects.all().delete()
    fichero = SimpleUploadedFile("lista.csv", "término\nMinisterio de Hacienda\nJuan\n\nMadrid\n".encode())
    r = client.post("/excepciones/nueva/", LISTA | {"fichero": fichero}, follow=True)
    texto = mensajes(r)
    assert "se ha guardado con 4 términos" in texto
    assert "1 término repetido" in texto
    assert "Revisa estos términos" in texto and "Juan, Madrid" in texto
    lista = ListaExcepciones.objects.get()
    assert lista.abrir()["terminos"] == ["Ayuntamiento de Ávila", "Ministerio de Hacienda", "Juan", "Madrid"]
    assert b"Hacienda" not in bytes(lista.definicion)
    r = Registro.objects.get()
    assert (r.operacion, r.detalle) == ("crear_lista", {"motivo": "personal", "registros": 4})
    assert "Hacienda" not in str(r.detalle)


@pytest.mark.parametrize(
    ("cambios", "error"),
    [
        ({"terminos": "\n...\n"}, "ningún término válido"),
        ({"nombre": ""}, "obligatorio"),
        ({"fichero": SimpleUploadedFile("g.txt", b"x" * (1024**2 + 1))}, "más de 1 MB"),
    ],
)
def test_errores(client, usuario, cambios, error):
    r = client.post("/excepciones/nueva/", LISTA | cambios)
    assert r.status_code == 200 and error in r.content.decode()


def test_modificar_y_borrar(client, usuario):
    client.post("/excepciones/nueva/", LISTA)
    lista = ListaExcepciones.objects.get()
    html = client.get(f"/excepciones/{lista.pk}/").content.decode()
    assert "Ministerio de Hacienda" in html
    client.post(
        f"/excepciones/{lista.pk}/", LISTA | {"completa": "", "tildes": "on", "infotipos": ["ORGANIZACION"]}
    )
    d = ListaExcepciones.objects.get().abrir()
    assert (d["completa"], d["tildes"], d["mayusculas"], d["infotipos"]) == (
        False,
        True,
        False,
        ["ORGANIZACION"],
    )
    client.post(f"/excepciones/{lista.pk}/borrar/")
    assert not ListaExcepciones.objects.exists()
    assert [r.operacion for r in Registro.objects.order_by("pk")][-3:] == [
        "crear_lista",
        "cambiar_lista",
        "borrar_lista",
    ]


@pytest.mark.usefixtures("ldap_de_prueba")
def test_ambitos(client):
    entrar(client, "admin")
    assert (
        client.post("/administracion/excepciones/nueva/", LISTA)["Location"] == "/administracion/excepciones/"
    )
    assert ListaExcepciones.objects.get().propietario is None
    client.post("/salir/")
    entrar(client, "usuario")
    g = ListaExcepciones.objects.get()
    assert client.get(f"/excepciones/{g.pk}/").status_code == 404
    assert client.get("/administracion/excepciones/").status_code == 403
    otro = ListaExcepciones(propietario=get_user_model().objects.create(username="otro"), nombre="Ajena")
    otro.poner({"terminos": ["x"]})
    otro.save()
    assert client.get(f"/excepciones/{otro.pk}/").status_code == 404


# --- En el asistente


def test_las_listas_se_aplican(client, usuario, monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    texto = "Lo firma Ana Ruiz, del Ayuntamiento de Ávila, ante el Ministerio de Hacienda."

    def detectar(texto, configuracion, infotipos, avanzar):
        valores = [
            ("PERSONA", "Ana Ruiz"),
            ("ORGANIZACION", "Ayuntamiento de Ávila"),
            ("ORGANIZACION", "Ministerio de Hacienda"),
        ]
        return [Deteccion(texto.index(v), texto.index(v) + len(v), i) for i, v in valores], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    propia = ListaExcepciones(propietario=usuario, nombre="Mía")
    propia.poner({"terminos": ["AYUNTAMIENTO DE AVILA"], "completa": True, "infotipos": ["ORGANIZACION"]})
    propia.save()
    estricta = ListaExcepciones(nombre="Global")
    estricta.poner({"terminos": ["ministerio de hacienda"], "mayusculas": True})
    estricta.save()
    destino = client.post("/texto/", {"texto": texto})["Location"]
    client.post(destino, {"modo": "anonimizar:tokenizar"})
    datos = destino.replace("modo", "datos")
    html = client.get(datos).content.decode()
    assert "Mía" in html and "Global (global)" in html
    client.post(
        datos, {"infotipos": ["PERSONA", "ORGANIZACION"], "listas": [str(propia.pk), str(estricta.pk)]}
    )
    procesar(enviados.pop())
    t = Trabajo.objects.get()
    resultado = client.get(f"/trabajos/{t.pk}/resultado/").content.decode()
    # La global distingue mayúsculas, así que no exceptúa «Ministerio de Hacienda».
    assert resultado == "Lo firma [PER], del Ayuntamiento de Ávila, ante el [ORG]."
    assert b"AVILA" not in bytes(t.privado)


def test_una_lista_ajena_no_se_puede_elegir(client, usuario):
    ajena = ListaExcepciones(propietario=get_user_model().objects.create(username="otro"), nombre="Ajena")
    ajena.poner({"terminos": ["x"]})
    ajena.save()
    propia = ListaExcepciones(propietario=usuario, nombre="Mía")
    propia.poner({"terminos": ["y"]})
    propia.save()
    destino = client.post("/texto/", {"texto": "x"})["Location"]
    client.post(destino, {"modo": "anonimizar:tokenizar"})
    r = client.post(destino.replace("modo", "datos"), {"infotipos": ["PERSONA"], "listas": [str(ajena.pk)]})
    assert r.status_code == 200 and "Ajena" not in r.content.decode()
