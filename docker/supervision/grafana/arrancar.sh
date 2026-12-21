#!/bin/sh
# Prepara la entrada a Grafana con el directorio de la aplicación (las mismas variables LDAP_* de `.env`) y
# arranca Grafana. Los grupos de administración entran como administradores; los de auditoría, para consultar.
# Nadie más puede entrar: no hay cuenta local.
set -eu

toml() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

grupos() { # <variable con DN separados por ;> <papel> <administra Grafana>
    printf '%s\n' "$1" | tr ';' '\n' | while IFS= read -r dn; do
        dn=$(printf '%s' "$dn" | sed 's/^ *//; s/ *$//')
        [ -n "$dn" ] || continue
        printf '\n[[servers.group_mappings]]\ngroup_dn = "%s"\norg_role = "%s"\ngrafana_admin = %s\n' \
            "$(toml "$dn")" "$2" "$3"
    done
}

if [ -z "${LDAP_SERVIDOR:-}" ]; then
    echo "Sin LDAP_SERVIDOR nadie puede entrar en Grafana: indica el directorio en .env." >&2
    export GF_AUTH_LDAP_ENABLED=false
    exec /run.sh "$@"
fi

case $LDAP_SERVIDOR in
    ldaps://*) ssl=true ;;
    ldap://*) ssl=false ;;
    *) echo "LDAP_SERVIDOR debe empezar por ldaps:// o ldap://" >&2; exit 1 ;;
esac
direccion=${LDAP_SERVIDOR#*://}
direccion=${direccion%%/*}
equipo=${direccion%:*}
puerto=${direccion##*:}
if [ "$equipo" = "$direccion" ]; then
    if $ssl; then puerto=636; else puerto=389; fi
fi
starttls=false
[ "${LDAP_STARTTLS:-}" = 1 ] && starttls=true

if [ -n "${LDAP_CLAVE_FILE:-}" ]; then
    clave="\$__file{$LDAP_CLAVE_FILE}"
else
    clave='$__env{LDAP_CLAVE}'
fi
atributo=${LDAP_ATRIBUTO_USUARIO:-uid}
filtro_usuarios=$(printf '%s' "${LDAP_FILTRO_USUARIOS:-($atributo=%(user)s)}" | sed 's/%(user)s/%s/g')
# Con grupos anidados, la regla de Active Directory que sigue la cadena de miembros.
if [ "${LDAP_GRUPOS_ANIDADOS:-}" = 1 ]; then miembro="member:1.2.840.113556.1.4.1941:=%s"; else miembro="member=%s"; fi
filtro_grupos="(&${LDAP_FILTRO_GRUPOS:-(|(objectClass=groupOfNames)(objectClass=group))}($miembro))"

{
    cat <<FIN
[[servers]]
host = "$(toml "$equipo")"
port = $puerto
use_ssl = $ssl
start_tls = $starttls
ssl_skip_verify = false
FIN
    [ -n "${LDAP_CERTIFICADO_CA:-}" ] && printf 'root_ca_cert = "%s"\n' "$(toml "$LDAP_CERTIFICADO_CA")"
    cat <<FIN
bind_dn = "$(toml "${LDAP_USUARIO:?falta LDAP_USUARIO}")"
bind_password = "$clave"
search_filter = "$(toml "$filtro_usuarios")"
search_base_dns = ["$(toml "${LDAP_BASE_USUARIOS:?falta LDAP_BASE_USUARIOS}")"]
group_search_filter = "$(toml "$filtro_grupos")"
group_search_base_dns = ["$(toml "${LDAP_BASE_GRUPOS:?falta LDAP_BASE_GRUPOS}")"]
group_search_filter_user_attribute = "dn"

[servers.attributes]
username = "$(toml "$atributo")"
name = "$(toml "${LDAP_ATRIBUTO_NOMBRE:-givenName}")"
surname = "$(toml "${LDAP_ATRIBUTO_APELLIDOS:-sn}")"
email = "$(toml "${LDAP_ATRIBUTO_CORREO:-mail}")"
FIN
    grupos "${LDAP_GRUPOS_ADMINISTRADOR:-}" Admin true
    grupos "${LDAP_GRUPOS_AUDITOR:-}" Viewer false
} > /tmp/ldap.toml

export GF_AUTH_LDAP_ENABLED=true GF_AUTH_LDAP_CONFIG_FILE=/tmp/ldap.toml
exec /run.sh "$@"
