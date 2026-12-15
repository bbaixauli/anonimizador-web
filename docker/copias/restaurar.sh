#!/bin/sh
# Restaura una copia hecha con copiar.sh: ./docker/copias/restaurar.sh copias/anonimizador-AAAAMMDD-HHMMSS.dump
# Sustituye TODOS los datos actuales. Necesita las mismas CLAVES_CIFRADO que había al hacer la copia.
set -eu
fichero=$1
compose=${COMPOSE:-"docker compose -f compose.yaml"}
test -s "$fichero" || { echo "No existe la copia $fichero" >&2; exit 1; }
$compose stop web worker planificador
$compose up --detach --wait postgres
$compose exec -T postgres sh -c 'dropdb --username=anonimizador --force anonimizador && createdb --username=anonimizador anonimizador'
$compose exec -T postgres pg_restore --username=anonimizador --dbname=anonimizador --no-owner --no-privileges --exit-on-error < "$fichero"
# Aplica las migraciones pendientes y vuelve a dar los permisos a la cuenta de la aplicación.
$compose run --rm migrar
# Borra lo que caducó desde que se hizo la copia, antes de que nadie pueda verlo.
$compose run --rm migrar python manage.py shell -c "from trabajos.tareas import caducar_trabajos, caducar_correspondencias; caducar_trabajos(); caducar_correspondencias()"
$compose up --detach --wait
echo "Restaurada $fichero"
