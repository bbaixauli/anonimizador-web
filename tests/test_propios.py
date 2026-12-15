"""Infotipos propios: detección, probador, ámbitos y uso en el asistente."""

import re
import time

import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model

from auditoria.models import Registro
from catalogo.models import InfotipoPropio
from motor.deteccion import Deteccion
from motor.llm import Uso
from motor.propios import ErrorPatron, PatronCostoso, Propio, formato_a_patron
from parametros.valores import guardar
from trabajos import modelo
from trabajos.models import Trabajo
from trabajos.tareas import procesar

pytestmark = pytest.mark.django_db(transaction=True)

EXPEDIENTE = {
    "nombre": "Número de expediente",
    "etiqueta": "EXPTE",
    "formatos": "EXP/####/######",
    "contexto": "",
    "ejemplos": "EXP/2025/000123",
    "activo": "on",
}


def hallar(propio, texto, **kw):
    return [texto[d.inicio : d.fin] for d in propio.detectar(texto, **kw)]


# --- Motor


@pytest.mark.parametrize(
    ("formato", "valido", "no_valido"),
    [
        ("EXP/####/######", "EXP/2025/000123", "EXP/2025/00012"),
        ("@@-####", "ÑA-1234", "1A-1234"),
        ("??? ##", "A1b 12", "A_b 12"),
        ("POL.#", "POL.7", "POLX7"),
    ],
)
def test_formatos(formato, valido, no_valido):
    p = Propio("X", (formato_a_patron(formato),))
    assert hallar(p, f"Ver {valido}.") == [valido]
    assert hallar(p, f"Ver {no_valido}.") == []


def test_no_se_detecta_dentro_de_otra_palabra():
    assert hallar(Propio("X", (formato_a_patron("####"),)), "A12345 y 1234 y x1234") == ["1234"]


def test_terminos_sin_mayusculas_ni_tildes():
    p = Propio("X", terminos=("diabetes tipo 2", "Óscar"))
    assert hallar(p, "Padece DIABETES  tipo 2. Es oscar, no Oscarito.") == ["DIABETES  tipo 2", "oscar"]


def test_contexto():
    p = Propio("X", (formato_a_patron("########"),), contexto=("historia clínica",))
    texto = "Historia Clinica: 12345678. Teléfono del centro 87654321."
    assert hallar(p, texto) == ["12345678"]


@pytest.mark.parametrize("patron", [r"(a+)+$", r"((a|aa)+)+c", r"(?:a{1,1000}){1,1000}b", r"(?R)"])
def test_un_patron_costoso_se_interrumpe(patron):
    t0 = time.perf_counter()
    with pytest.raises((PatronCostoso, ErrorPatron)):
        Propio("X", (patron,)).detectar("a" * 30_000 + "!", espera=0.5)
    assert time.perf_counter() - t0 < 3


@pytest.mark.parametrize("patron", [r"(((a{1000}){1000}){1000}){1000}", "(a", "x" * 600])
def test_patrones_rechazados(patron):
    t0 = time.perf_counter()
    with pytest.raises(ErrorPatron):
        Propio("X", (patron,)).compilar()
    assert time.perf_counter() - t0 < 1


# --- Páginas


@pytest.fixture
def usuario(client, ldap_de_prueba):
    entrar(client, "usuario")
    return get_user_model().objects.get(username="usuario")


def test_crear_probar_y_usar(client, usuario, monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    monkeypatch.setattr(modelo, "detectar", lambda *a: ([], Uso()))
    Registro.objects.all().delete()
    texto = "Expediente EXP/2025/000123 y EXP/2025/99."
    r = client.post("/tipos-de-dato/nuevo/", EXPEDIENTE | {"prueba": texto, "probar": "1"})
    assert "<mark>EXP/2025/000123</mark> y EXP/2025/99." in r.content.decode()
    assert not InfotipoPropio.objects.exists()  # probar no guarda
    assert client.post("/tipos-de-dato/nuevo/", EXPEDIENTE)["Location"] == "/tipos-de-dato/"
    i = InfotipoPropio.objects.get()
    assert (i.propietario, i.etiqueta, Registro.objects.get().detalle) == (
        usuario,
        "EXPTE",
        {"motivo": "personal"},
    )
    # En el asistente
    destino = client.post("/texto/", {"texto": texto})["Location"]
    client.post(destino, {"modo": "pseudonimizar:tokenizar"})
    assert "Número de expediente" in client.get(destino.replace("modo", "datos")).content.decode()
    r = client.post(destino.replace("modo", "datos"), {"infotipos": [i.codigo]})
    procesar(enviados.pop())
    t = Trabajo.objects.get()
    assert t.estado == "terminado"
    assert (
        client.get(f"/trabajos/{t.pk}/resultado/").content.decode() == "Expediente [EXPTE_1] y EXP/2025/99."
    )
    assert "Número de expediente" in client.get(r["Location"]).content.decode()


def test_un_patron_costoso_hace_fallar_el_trabajo_sin_bloquear(client, usuario, monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    monkeypatch.setattr("motor.propios.Propio.detectar.__defaults__", (0.5,))
    i = InfotipoPropio(propietario=usuario, nombre="Malo", etiqueta="MALO")
    i.poner({"patrones": [r"((a|aa)+)+c"], "terminos": [], "contexto": [], "descripcion": ""})
    i.save()
    destino = client.post("/texto/", {"texto": "a" * 30_000})["Location"]
    client.post(destino, {"modo": "anonimizar:tokenizar"})
    client.post(destino.replace("modo", "datos"), {"infotipos": [i.codigo]})
    t0 = time.perf_counter()
    procesar(enviados.pop())
    assert time.perf_counter() - t0 < 5
    assert Trabajo.objects.get().documentos.get().error == "patron_costoso"


@pytest.mark.parametrize(
    ("cambios", "error"),
    [
        ({"formatos": "", "ejemplos": ""}, "Indica cómo se reconoce"),
        ({"etiqueta": "PER"}, "Ya la usa otro"),
        ({"etiqueta": "exp"}, "Usa solo mayúsculas"),
        ({"patrones": "(a"}, "no es válida"),
        ({"ejemplos": "EXP/25/1"}, "No se detectan: EXP/25/1"),
        ({"terminos": "ab"}, "al menos tres caracteres"),
    ],
)
def test_errores(client, usuario, cambios, error):
    r = client.post("/tipos-de-dato/nuevo/", EXPEDIENTE | cambios)
    assert r.status_code == 200 and error in r.content.decode()


def test_nombres_repetidos_por_ambito(client, usuario):
    client.post("/tipos-de-dato/nuevo/", EXPEDIENTE)
    r = client.post("/tipos-de-dato/nuevo/", EXPEDIENTE | {"etiqueta": "OTRA"})
    assert "Ya hay un tipo de dato con este nombre" in r.content.decode()
    InfotipoPropio.objects.update(propietario=None)  # uno global no impide uno personal
    assert client.post("/tipos-de-dato/nuevo/", EXPEDIENTE)["Location"] == "/tipos-de-dato/"


def test_plantillas(client, usuario):
    html = client.get("/tipos-de-dato/").content.decode()
    for nombre in (
        "expediente",
        "empleado",
        "contribuyente",
        "historia clínica",
        "colegiado",
        "póliza",
        "Matrícula",
    ):
        assert nombre.lower() in html.lower()
    assert "EXP/####/######" in client.get("/tipos-de-dato/nuevo/?plantilla=expediente").content.decode()


def test_modificar_desactivar_y_borrar(client, usuario):
    client.post("/tipos-de-dato/nuevo/", EXPEDIENTE)
    i = InfotipoPropio.objects.get()
    assert "EXP/####/######" in client.get(f"/tipos-de-dato/{i.pk}/").content.decode()
    client.post(f"/tipos-de-dato/{i.pk}/", EXPEDIENTE | {"activo": ""})
    i.refresh_from_db()
    assert not i.activo
    destino = client.post("/texto/", {"texto": "x"})["Location"]
    client.post(destino, {"modo": "anonimizar:tokenizar"})
    assert "Número de expediente" not in client.get(destino.replace("modo", "datos")).content.decode()
    client.post(f"/tipos-de-dato/{i.pk}/borrar/")
    assert not InfotipoPropio.objects.exists()
    assert [r.operacion for r in Registro.objects.order_by("pk")][-3:] == [
        "crear_infotipo",
        "cambiar_infotipo",
        "borrar_infotipo",
    ]


def test_la_definicion_se_guarda_cifrada(client, usuario):
    client.post("/tipos-de-dato/nuevo/", EXPEDIENTE | {"terminos": "Ana Ruiz Gil"})
    assert b"Ruiz" not in bytes(InfotipoPropio.objects.get().definicion)


@pytest.mark.usefixtures("ldap_de_prueba")
def test_ambitos(client):
    entrar(client, "usuario")
    otro = get_user_model().objects.create(username="otro")
    ajeno = InfotipoPropio.objects.create(propietario=otro, nombre="Ajeno", etiqueta="AJ", definicion=b"")
    global_ = InfotipoPropio.objects.create(nombre="Global", etiqueta="GL", definicion=b"")
    for i in (ajeno, global_):
        assert client.get(f"/tipos-de-dato/{i.pk}/").status_code == 404
        assert client.post(f"/tipos-de-dato/{i.pk}/borrar/").status_code == 404
    assert client.get("/administracion/tipos-de-dato/").status_code == 403
    assert "Ajeno" not in client.get("/tipos-de-dato/").content.decode()
    client.post("/salir/")
    entrar(client, "admin")
    assert (
        client.post("/administracion/tipos-de-dato/nuevo/", EXPEDIENTE)["Location"]
        == "/administracion/tipos-de-dato/"
    )
    nuevo = InfotipoPropio.objects.get(nombre=EXPEDIENTE["nombre"])
    assert nuevo.propietario is None and Registro.objects.first().detalle == {"motivo": "global"}
    assert client.get(f"/administracion/tipos-de-dato/{ajeno.pk}/").status_code == 404
    assert client.get("/tipos-de-dato/").status_code == 403  # el administrador no tiene trabajos


@pytest.mark.usefixtures("ldap_de_prueba")
def test_desactivar_predefinidos(client, monkeypatch):
    entrar(client, "usuario")
    guardar("infotipos", {"desactivados": ["FECHA", "URL"]})
    g = InfotipoPropio(nombre="Póliza global", etiqueta="POLG")
    g.poner({"patrones": [], "terminos": ["póliza 1"], "contexto": [], "descripcion": ""})
    g.save()
    destino = client.post("/texto/", {"texto": "x"})["Location"]
    client.post(destino, {"modo": "anonimizar:tokenizar"})
    html = client.get(destino.replace("modo", "datos")).content.decode()
    assert "Otras fechas" not in html and "Direcciones web" not in html
    assert "Nombres y apellidos" in html and "Póliza global" in html
    assert client.post(destino.replace("modo", "datos"), {"infotipos": ["FECHA"]}).status_code == 200


def test_el_probador_usa_el_modelo(client, usuario, monkeypatch):
    def detectar(texto, configuracion, infotipos, avanzar):
        assert configuracion["modelo"]["espera"] <= 20 and "Ejemplos: P-1" in infotipos["PRUEBA"]
        return [Deteccion(m.start(), m.end(), "PRUEBA") for m in re.finditer("P-9", texto)], Uso()

    monkeypatch.setattr(modelo, "detectar", detectar)
    datos = {"nombre": "Póliza", "etiqueta": "POL", "descripcion": "número de póliza", "ejemplos": "P-1"}
    r = client.post("/tipos-de-dato/nuevo/", datos | {"prueba": "La P-9.", "probar": "1"})
    assert "La <mark>P-9</mark>." in r.content.decode()
