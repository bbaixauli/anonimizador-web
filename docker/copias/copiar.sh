#!/bin/sh
# Copia de seguridad de la base de datos: ./docker/copias/copiar.sh [carpeta]
# Ejecútalo desde la carpeta del proyecto. Las claves de `.env` no se copian: guárdalas aparte.
# Redis no se copia: solo tiene la cola, que la aplicación reconstruye sola tras restaurar.
set -eu
carpeta=${1:-copias}
compose=${COMPOSE:-"docker compose -f compose.yaml"}
mkdir -p "$carpeta"
umask 077
fichero="$carpeta/anonimizador-$(date +%Y%m%d-%H%M%S).dump"
$compose exec -T postgres pg_dump --username=anonimizador --format=custom --no-owner --no-privileges anonimizador > "$fichero.parcial"
mv "$fichero.parcial" "$fichero"
echo "$fichero"
