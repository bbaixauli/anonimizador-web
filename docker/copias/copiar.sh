#!/bin/sh
# Copia de seguridad de la base de datos, y de la de Keycloak si se usa el perfil identidad:
# ./docker/copias/copiar.sh [carpeta]
# Ejecútalo desde la carpeta del proyecto. Las claves de `.env` no se copian: guárdalas aparte.
# Redis no se copia: solo tiene la cola, que la aplicación reconstruye sola tras restaurar.
set -eu
carpeta=${1:-copias}
compose=${COMPOSE:-"docker compose -f compose.yaml"}
mkdir -p "$carpeta"
umask 077
fecha=$(date +%Y%m%d-%H%M%S)
fichero="$carpeta/anonimizador-$fecha.dump"
$compose exec -T postgres pg_dump --username=anonimizador --format=custom --no-owner --no-privileges anonimizador > "$fichero.parcial"
mv "$fichero.parcial" "$fichero"
echo "$fichero"
# Keycloak: las cuentas con su segundo factor, la configuración del realm y sus eventos.
if [ "$($compose exec -T postgres psql --username=anonimizador --dbname=anonimizador --tuples-only --no-align \
    --command="SELECT 1 FROM pg_database WHERE datname = 'keycloak'")" = 1 ]; then
    fichero="$carpeta/keycloak-$fecha.dump"
    $compose exec -T postgres pg_dump --username=anonimizador --format=custom --no-owner --no-privileges keycloak > "$fichero.parcial"
    mv "$fichero.parcial" "$fichero"
    echo "$fichero"
fi
