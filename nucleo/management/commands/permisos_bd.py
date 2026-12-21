import os

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from psycopg import sql

from auditoria.models import Registro

CUENTA = "anonimizador_app"
KEYCLOAK = "keycloak"  # cuenta y base de datos del Keycloak del perfil identidad


class Command(BaseCommand):
    help = (
        "Crea la cuenta de base de datos de la aplicación y le da los permisos justos, y la base de datos de "
        "Keycloak si se usa el perfil identidad. Se ejecuta tras migrar."
    )

    def handle(self, **options):
        self._aplicacion()
        if clave := os.environ.get("KEYCLOAK_BD_CLAVE", ""):
            self._keycloak(clave)

    @transaction.atomic
    def _aplicacion(self):
        clave = os.environ.get("POSTGRES_CLAVE_APP", "")
        if not clave:
            raise CommandError("falta la variable de entorno POSTGRES_CLAVE_APP")
        cuenta = sql.Identifier(CUENTA)
        with connection.cursor() as c:

            def ejecutar(orden: str, **partes):
                c.execute(sql.SQL(orden).format(cuenta=cuenta, **partes))

            c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [CUENTA])
            if not c.fetchone():
                ejecutar("CREATE ROLE {cuenta}")
            ejecutar(
                "ALTER ROLE {cuenta} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {clave}",
                clave=sql.Literal(clave),
            )
            ejecutar("GRANT USAGE ON SCHEMA public TO {cuenta}")
            ejecutar("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {cuenta}")
            ejecutar("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {cuenta}")
            # La auditoría es de solo inserción, y las migraciones no son cosa de la aplicación.
            for tabla in (Registro._meta.db_table, "django_migrations"):
                ejecutar("REVOKE ALL ON {tabla} FROM {cuenta}", tabla=sql.Identifier(tabla))
                ejecutar("GRANT SELECT ON {tabla} TO {cuenta}", tabla=sql.Identifier(tabla))
            ejecutar("GRANT INSERT ON {tabla} TO {cuenta}", tabla=sql.Identifier(Registro._meta.db_table))
            # Ninguna otra cuenta (la de Keycloak, por ejemplo) puede conectarse a la base de datos.
            base = sql.Identifier(connection.settings_dict["NAME"])
            ejecutar("REVOKE CONNECT ON DATABASE {base} FROM PUBLIC", base=base)
            ejecutar("GRANT CONNECT ON DATABASE {base} TO {cuenta}", base=base)
        self.stdout.write(f"Permisos de «{CUENTA}» actualizados")

    def _keycloak(self, clave: str):
        """Su propia cuenta y base de datos, en el mismo PostgreSQL. CREATE DATABASE no admite transacciones."""
        cuenta = sql.Identifier(KEYCLOAK)
        with connection.cursor() as c:
            c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [KEYCLOAK])
            if not c.fetchone():
                c.execute(sql.SQL("CREATE ROLE {}").format(cuenta))
            c.execute(
                sql.SQL("ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(
                    cuenta, sql.Literal(clave)
                )
            )
            c.execute("SELECT 1 FROM pg_database WHERE datname = %s", [KEYCLOAK])
            if not c.fetchone():
                c.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(cuenta, cuenta))
            c.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(cuenta))
        self.stdout.write(f"Base de datos de Keycloak «{KEYCLOAK}» preparada")
