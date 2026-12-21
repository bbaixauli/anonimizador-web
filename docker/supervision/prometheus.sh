#!/bin/sh
# Deja el token de supervisión en un fichero, que es como lo lee Prometheus, y arranca Prometheus.
set -eu
umask 077
if [ -n "${TOKEN_SUPERVISION_FILE:-}" ]; then
    cp "$TOKEN_SUPERVISION_FILE" /tmp/token
else
    printf '%s' "${TOKEN_SUPERVISION:?falta TOKEN_SUPERVISION}" > /tmp/token
fi
unset TOKEN_SUPERVISION
exec /bin/prometheus --config.file=/etc/prometheus/prometheus.yml --storage.tsdb.path=/prometheus \
    --storage.tsdb.retention.time="${RETENCION_METRICAS:-30d}" "$@"
