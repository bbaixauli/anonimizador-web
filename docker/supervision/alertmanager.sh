#!/bin/sh
# Prepara Alertmanager con el correo de la aplicación (SMTP_* de `.env`) y lo arranca. Sin ALERTAS_CORREO, las
# alertas solo se ven en Grafana.
set -eu
umask 077
if [ -n "${SMTP_CLAVE_FILE:-}" ]; then
    cp "$SMTP_CLAVE_FILE" /tmp/smtp_clave
else
    printf '%s' "${SMTP_CLAVE:-}" > /tmp/smtp_clave
fi
unset SMTP_CLAVE

if [ -z "${ALERTAS_CORREO:-}" ] || [ -z "${SMTP_SERVIDOR:-}" ]; then
    printf 'route: { receiver: nadie }\nreceivers: [{ name: nadie }]\n' > /tmp/alertmanager.yml
else
    case ${SMTP_CIFRADO:-} in
        ssl) puerto=${SMTP_PUERTO:-465}; tls=false ;;  # TLS desde el principio: Alertmanager lo usa en el 465
        starttls) puerto=${SMTP_PUERTO:-587}; tls=true ;;
        *) puerto=${SMTP_PUERTO:-25}; tls=false ;;
    esac
    {
        printf 'global:\n'
        printf '  smtp_smarthost: "%s:%s"\n' "$SMTP_SERVIDOR" "$puerto"
        printf '  smtp_from: "%s"\n' "${ALERTAS_REMITENTE:?falta ALERTAS_REMITENTE}"
        printf '  smtp_require_tls: %s\n' "$tls"
        if [ -n "${SMTP_USUARIO:-}" ]; then
            printf '  smtp_auth_username: "%s"\n  smtp_auth_password_file: /tmp/smtp_clave\n' "$SMTP_USUARIO"
        fi
        printf 'route:\n  receiver: correo\n  group_by: [alertname]\n  repeat_interval: 12h\n'
        printf 'receivers:\n  - name: correo\n    email_configs:\n'
        printf '%s\n' "$ALERTAS_CORREO" | tr ',;' '\n\n' | while IFS= read -r a; do
            a=$(printf '%s' "$a" | sed 's/^ *//; s/ *$//')
            [ -n "$a" ] && printf '      - to: "%s"\n' "$a"
        done
    } > /tmp/alertmanager.yml
fi
exec /bin/alertmanager --config.file=/tmp/alertmanager.yml --storage.path=/alertmanager "$@"
