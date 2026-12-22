import logging
from datetime import timedelta

import pytest
from ayuda_ldap import entrar
from django.contrib.auth.decorators import permission_required
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection, transaction
from django.urls import path
from django.utils import timezone

from auditoria.models import Operacion, Registro, Resultado
from auditoria.registro import registrar
from configuracion.urls import urlpatterns as propias
from nucleo.logs import SinDatos
from usuarios.roles import Permiso

urlpatterns = [
    *propias,
    path(
        "prueba/",
        permission_required(Permiso.ADMINISTRAR, raise_exception=True)(lambda _: None),
        name="prueba",
    ),
]


def ultimo() -> Registro:
    return Registro.objects.first()


@pytest.mark.django_db
@pytest.mark.usefixtures("ldap_de_prueba")
@pytest.mark.urls(__name__)
def test_accesos(client):
    entrar(client, "usuario", headers={"x-forwarded-for": "203.0.113.7"})
    r = ultimo()
    assert (r.usuario, r.direccion, r.operacion, r.resultado) == (
        "usuario",
        "203.0.113.7",
        "entrar",
        "correcto",
    )
    client.get("/prueba/")
    assert (ultimo().operacion, ultimo().usuario) == ("acceso_denegado", "usuario")
    assert ultimo().detalle == {"vista": "prueba"}
    client.post("/salir/")
    assert (ultimo().operacion, ultimo().usuario) == ("salir", "usuario")


@pytest.mark.django_db
@pytest.mark.usefixtures("ldap_de_prueba")
def test_accesos_rechazados(client, settings, caplog):
    entrar(client, "MiContrasena123", "x")
    assert (ultimo().usuario, ultimo().detalle) == ("", {"motivo": "invalid_login"})
    caplog.clear()
    entrar(client, "ajeno")
    assert (ultimo().usuario, ultimo().detalle) == ("ajeno", {"motivo": "sin_permiso"})
    # En el log, para poder avisar, pero sin el usuario ni la dirección.
    texto = "\n".join(r.getMessage() for r in caplog.records if r.name == "auditoria.registro")
    assert texto == f"entrar rechazado (registro {ultimo().pk}) motivo=sin_permiso"
    settings.AUTH_LDAP_SERVER_URI = "ldaps://127.0.0.1:1"
    entrar(client, "usuario")
    assert (ultimo().resultado, ultimo().detalle) == ("error", {"motivo": "no_disponible"})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "detalle",
    [
        {"fichero": "contrato.pdf"},
        {"motivo": "Ana Ruiz Gil"},
        {"motivo": "x" * 81},
        {"detecciones": {"PERSONA": "Ana"}},
        {"detecciones": {"Ana Ruiz": 1}},
        {"parametros": ["Ana Ruiz"]},
        {"motivo": object()},
    ],
)
def test_no_admite_contenido(detalle):
    with pytest.raises(ValueError, match="no admite") as e:
        registrar(Operacion.ENTRAR, **detalle)
    assert "Ana" not in str(e.value)
    assert not Registro.objects.exists()


@pytest.mark.django_db
def test_la_cuenta_de_la_aplicacion_solo_puede_insertar_y_consultar(monkeypatch, cuenta_de_prueba):
    # Con otra cuenta (ver `cuenta_de_prueba`). La transacción de la prueba se deshace: también la cuenta.
    monkeypatch.setenv("POSTGRES_CLAVE_APP", "con 'comillas'")
    call_command("permisos_bd", verbosity=0)
    call_command("permisos_bd", verbosity=0)  # se repite en cada despliegue
    with connection.cursor() as c:
        c.execute(f"SET LOCAL ROLE {cuenta_de_prueba}")
        registrar(Operacion.ENTRAR, usuario="ana")
        assert Registro.objects.count() == 1
        for orden in (
            "UPDATE auditoria_registro SET usuario = 'otro'",
            "DELETE FROM auditoria_registro",
            "TRUNCATE auditoria_registro",
            "DROP TABLE auditoria_registro",
            "ALTER TABLE auditoria_registro DISABLE TRIGGER ALL",
            f"GRANT ALL ON auditoria_registro TO {cuenta_de_prueba}",
            "DELETE FROM django_migrations",
            "CREATE TABLE otra (x int)",
        ):
            # GRANT sin derecho a concederlo solo da un aviso: se comprueba después.
            if orden.startswith("GRANT"):
                with transaction.atomic():
                    c.execute(orden)
                continue
            with pytest.raises(DatabaseError), transaction.atomic():
                c.execute(orden)
        c.execute("SELECT has_table_privilege('auditoria_registro', 'UPDATE, DELETE, TRUNCATE')")
        assert c.fetchone() == (False,)
        c.execute("UPDATE usuarios_usuario SET last_name = ''")  # el resto de tablas funciona
        c.execute("RESET ROLE")


@pytest.mark.django_db
def test_caducar():
    viejo, reciente = registrar(Operacion.ENTRAR), registrar(Operacion.SALIR)
    Registro.objects.filter(pk=viejo.pk).update(fecha=timezone.now() - timedelta(days=100))
    with pytest.raises(CommandError):
        call_command("caducar_auditoria", dias=1)
    call_command("caducar_auditoria", dias=90, verbosity=0)
    assert set(Registro.objects.values_list("operacion", flat=True)) == {"salir", "caducar_auditoria"}
    assert ultimo().detalle["registros"] == 1 and ultimo().resultado == Resultado.CORRECTO
    assert Registro.objects.filter(pk=reciente.pk).exists()


def formatear(record) -> str:
    return SinDatos("{levelname} {message}", style="{").format(record)


def test_los_logs_no_incluyen_el_mensaje_de_las_excepciones(caplog):
    secreto = "Ana"  # fuera de la línea del error, que sí se cita en la traza
    try:
        try:
            raise ValueError(secreto)
        except ValueError as e:
            raise RuntimeError(secreto) from e
    except RuntimeError:
        logging.getLogger("prueba").exception("fallo al procesar")
    r = caplog.records[-1]
    logging.Formatter().format(r)  # otro manejador ya ha guardado el texto completo en el registro
    texto = formatear(r)
    assert "ValueError" in texto and "RuntimeError" in texto and "test_auditoria.py" in texto
    assert "Ana" not in texto


def test_los_logs_ocultan_los_argumentos_de_las_tareas():
    datos = {"name": "procesar", "exc": "ValueError('Ana')", "args": "('Ana',)", "kwargs": "{}"}
    r = logging.LogRecord("celery.app.trace", 40, "", 1, "%(name)s: %(exc)s %(args)s", (datos,), None)
    assert formatear(r) == "ERROR procesar: … …"


@pytest.mark.parametrize(
    ("mensaje", "esperado"),
    [
        ("correo ana@ejemplo.es", "correo [dato oculto]"),
        ("12345678Z y X1234567L", "[dato oculto] y [dato oculto]"),
        ("12.345.678-Z", "[dato oculto]"),
        ("ES91 2100 0418 4502 0005 1332", "[dato oculto]"),
        ("llama al 600 123 456", "llama al [dato oculto]"),
        ("trabajo 0b12345678-1234-4a00-9abc-600123456789", "trabajo 0b12345678-1234-4a00-9abc-600123456789"),
        ("2026-12-14 21:54:45 puerto 5432 10.89.0.6", "2026-12-14 21:54:45 puerto 5432 10.89.0.6"),
    ],
)
def test_filtro_de_los_logs(mensaje, esperado):
    assert formatear(logging.LogRecord("x", 20, "", 1, mensaje, None, None)) == f"INFO {esperado}"


@pytest.mark.django_db(transaction=True)
def test_prepara_la_base_de_datos_de_keycloak(monkeypatch, cuenta_de_prueba):
    from nucleo.management.commands import permisos_bd

    monkeypatch.setattr(permisos_bd, "KEYCLOAK", "keycloak_prueba")
    monkeypatch.setenv("POSTGRES_CLAVE_APP", "app")
    monkeypatch.setenv("KEYCLOAK_BD_CLAVE", "con 'comillas'")
    try:
        call_command("permisos_bd", verbosity=0)
        call_command("permisos_bd", verbosity=0)  # se repite en cada despliegue
        with connection.cursor() as c:
            c.execute(
                "SELECT pg_get_userbyid(datdba), has_database_privilege('keycloak_prueba', current_database(), "
                "'CONNECT') FROM pg_database WHERE datname = 'keycloak_prueba'"
            )
            # Es suya, y no puede entrar en la de la aplicación.
            assert c.fetchone() == ("keycloak_prueba", False)
    finally:
        with connection.cursor() as c:
            c.execute("DROP DATABASE IF EXISTS keycloak_prueba")
            c.execute("DROP ROLE IF EXISTS keycloak_prueba")
            # Esta prueba confirma sus cambios: la cuenta de la aplicación de prueba se borra con sus permisos.
            c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [cuenta_de_prueba])
            if c.fetchone():
                c.execute(f"DROP OWNED BY {cuenta_de_prueba}")
                c.execute(f"DROP ROLE {cuenta_de_prueba}")


@pytest.mark.django_db(transaction=True)
def test_las_pruebas_no_tocan_la_cuenta_de_la_aplicacion(monkeypatch):
    """La contraseña de `anonimizador_app` del PostgreSQL local, que puede ser el de Docker Compose, no cambia (#179)."""
    from nucleo.management.commands import permisos_bd

    def huella():
        with connection.cursor() as c:
            c.execute("SELECT rolpassword FROM pg_authid WHERE rolname = 'anonimizador_app'")
            return c.fetchone()

    antes = huella()
    monkeypatch.setenv("POSTGRES_CLAVE_APP", "otra")
    try:
        call_command("permisos_bd", verbosity=0)
        assert permisos_bd.CUENTA != "anonimizador_app" and huella() == antes
    finally:
        with connection.cursor() as c:
            c.execute(f"DROP OWNED BY {permisos_bd.CUENTA}")
            c.execute(f"DROP ROLE {permisos_bd.CUENTA}")
