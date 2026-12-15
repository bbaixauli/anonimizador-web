import pytest
from ayuda_ldap import entrar
from django.contrib.auth import get_user_model

from auditoria.models import Registro
from catalogo.models import InfotipoPropio, ListaExcepciones, Perfil, PerfilPorDefecto
from trabajos.models import Trabajo
from trabajos.tareas import procesar

pytestmark = pytest.mark.django_db(transaction=True)
PERFIL = {
    "nombre": "Sentencias",
    "infotipos": ["PERSONA", "DNI"],
    "excepciones": "Juzgado nº 3\n\nJuzgado nº 3",
}


@pytest.fixture
def usuario(client, ldap_de_prueba):
    entrar(client, "usuario")
    return get_user_model().objects.get(username="usuario")


def perfil(nombre, propietario=None, **definicion) -> Perfil:
    p = Perfil(propietario=propietario, nombre=nombre)
    p.poner({"infotipos": ["PERSONA"], "listas": [], "excepciones": []} | definicion)
    p.save()
    return p


def paso_datos(client, texto="Ana Ruiz") -> str:
    destino = client.post("/texto/", {"texto": texto})["Location"]
    client.post(destino, {"modo": "anonimizar:tokenizar"})
    return destino.replace("modo", "datos")


# --- Gestión


def test_crear_modificar_duplicar_y_borrar(client, usuario):
    assert client.post("/perfiles/nuevo/", PERFIL)["Location"] == "/perfiles/"
    p = Perfil.objects.get()
    assert p.propietario == usuario
    assert p.abrir() == {"infotipos": ["PERSONA", "DNI"], "listas": [], "excepciones": ["Juzgado nº 3"]}
    assert b"Juzgado" not in bytes(p.definicion)
    assert Registro.objects.first().operacion == "crear_perfil"
    assert (
        "Ya hay un perfil"
        in client.post("/perfiles/nuevo/", PERFIL | {"nombre": "sentencias"}).content.decode()
    )

    html = client.get(f"/perfiles/{p.pk}/").content.decode()
    assert "Juzgado nº 3" in html
    client.post(f"/perfiles/{p.pk}/", PERFIL | {"infotipos": ["EMAIL"]})
    p.refresh_from_db()
    assert p.abrir()["infotipos"] == ["EMAIL"]

    copia = client.get(f"/perfiles/nuevo/?desde={p.pk}").content.decode()
    assert "Copia de Sentencias" in copia and "Juzgado nº 3" in copia
    assert Perfil.objects.count() == 1  # duplicar no guarda nada hasta enviar
    assert client.get("/perfiles/nuevo/?desde=no-es-un-uuid").status_code == 404

    PerfilPorDefecto.poner(usuario, p)
    assert client.post(f"/perfiles/{p.pk}/borrar/")["Location"] == "/perfiles/"
    assert not Perfil.objects.exists() and not PerfilPorDefecto.objects.exists()
    assert Registro.objects.first().operacion == "borrar_perfil"


def test_ambitos(client, ldap_de_prueba):
    entrar(client, "admin")
    assert client.post("/administracion/perfiles/nuevo/", PERFIL)["Location"] == "/administracion/perfiles/"
    g = Perfil.objects.get()
    assert g.propietario is None
    client.post("/administracion/perfiles/por-defecto/", {"perfil": str(g.pk)})
    assert PerfilPorDefecto.objects.get(usuario=None).perfil == g
    client.post("/salir/")

    entrar(client, "usuario")
    # Un usuario no puede modificar ni borrar los globales, pero sí verlos, duplicarlos y elegirlos.
    assert client.get(f"/perfiles/{g.pk}/").status_code == 404
    assert client.post(f"/perfiles/{g.pk}/borrar/").status_code == 404
    assert client.get("/administracion/perfiles/").status_code == 403
    assert client.post("/administracion/perfiles/por-defecto/", {"perfil": ""}).status_code == 403
    html = client.get("/perfiles/").content.decode()
    assert "Sentencias" in html and "El del sistema (Sentencias)" in html
    assert "Copia de Sentencias" in client.get(f"/perfiles/nuevo/?desde={g.pk}").content.decode()

    ajeno = perfil("Ajeno", get_user_model().objects.create(username="otro"))
    assert client.get(f"/perfiles/{ajeno.pk}/").status_code == 404
    assert client.get(f"/perfiles/nuevo/?desde={ajeno.pk}").status_code == 404
    assert client.post("/perfiles/por-defecto/", {"perfil": str(ajeno.pk)}).status_code == 404
    usuario = get_user_model().objects.get(username="usuario")
    client.post("/perfiles/por-defecto/", {"perfil": str(g.pk)})
    assert PerfilPorDefecto.objects.get(usuario=usuario).perfil == g
    client.post("/perfiles/por-defecto/", {"perfil": ""})
    assert not PerfilPorDefecto.objects.filter(usuario=usuario).exists()
    assert PerfilPorDefecto.objects.filter(usuario=None).exists()


def test_perfil_por_defecto():
    modelo = get_user_model()
    ana, luis = modelo.objects.create(username="ana"), modelo.objects.create(username="luis")
    sistema, propio = perfil("Sistema"), perfil("Propio", ana)
    assert PerfilPorDefecto.de(ana) is None
    PerfilPorDefecto.poner(None, sistema)
    PerfilPorDefecto.poner(ana, propio)
    assert PerfilPorDefecto.de(ana) == propio
    assert PerfilPorDefecto.de(luis) == sistema


# --- En el asistente


def test_se_propone_el_perfil_por_defecto(client, usuario):
    lista = ListaExcepciones(propietario=usuario, nombre="Organismos")
    lista.poner({"terminos": ["x"]})
    lista.save()
    p = perfil(
        "Mío", usuario, infotipos=["DNI", "NO_EXISTE"], listas=[str(lista.pk)], excepciones=["Juzgado"]
    )
    PerfilPorDefecto.poner(usuario, p)
    datos = paso_datos(client)
    r = client.get(datos)
    form = r.context["form"]
    assert form["infotipos"].value() == ["DNI"] and form["listas"].value() == [str(lista.pk)]
    assert form["excepciones"].value() == "Juzgado"
    assert r.context["perfil_actual"] == str(p.pk)


def test_aplicar_un_perfil_y_ajustarlo(client, usuario, monkeypatch):
    enviados = []
    monkeypatch.setattr(procesar, "apply_async", lambda args, countdown: enviados.append(args[0]))
    propio = InfotipoPropio(propietario=usuario, nombre="Expediente", etiqueta="EXP")
    propio.poner({"patrones": [r"EXP-\d+"], "terminos": [], "contexto": []})
    propio.save()
    p = perfil("Expedientes", usuario, infotipos=["DNI", propio.codigo], excepciones=["Ana Ruiz"])
    datos = paso_datos(client, "Ana Ruiz, DNI 12345678Z, EXP-123.")
    # Sin perfil por defecto, se marcan todos.
    assert "PERSONA" in client.get(datos).context["form"]["infotipos"].value()

    r = client.post(datos, {"perfil": str(p.pk), "aplicar_perfil": "1"})
    assert r["Location"] == datos
    form = client.get(datos).context["form"]
    assert form["infotipos"].value() == ["DNI", propio.codigo]
    assert form["excepciones"].value() == "Ana Ruiz"

    # Ajuste puntual: se quita el DNI en este trabajo, pero el perfil no cambia.
    client.post(datos, {"perfil": str(p.pk), "infotipos": [propio.codigo], "excepciones": "Ana Ruiz"})
    assert p.abrir()["infotipos"] == ["DNI", propio.codigo]
    procesar(enviados.pop())
    t = Trabajo.objects.get()
    assert client.get(f"/trabajos/{t.pk}/resultado/").content.decode() == "Ana Ruiz, DNI 12345678Z, [EXP]."

    # Borrar el perfil no afecta al trabajo hecho.
    p.delete()
    assert client.get(f"/trabajos/{t.pk}/resultado/").content.decode() == "Ana Ruiz, DNI 12345678Z, [EXP]."


def test_no_se_aplica_un_perfil_ajeno(client, usuario):
    ajeno = perfil("Ajeno", get_user_model().objects.create(username="otro"))
    datos = paso_datos(client)
    assert "Ajeno" not in client.get(datos).content.decode()
    assert client.post(datos, {"perfil": str(ajeno.pk), "aplicar_perfil": "1"}).status_code == 404
    assert client.post(datos, {"perfil": "x", "aplicar_perfil": "1"}).status_code == 404
    # «Ninguno» vuelve a marcar todos los tipos de dato.
    client.post(datos, {"perfil": "", "aplicar_perfil": "1"})
    assert "PERSONA" in client.get(datos).context["form"]["infotipos"].value()
