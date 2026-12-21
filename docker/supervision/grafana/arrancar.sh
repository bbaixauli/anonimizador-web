#!/bin/sh
# Prepara la entrada a Grafana y la arranca: con el proveedor OpenID Connect de la aplicación si hay
# GRAFANA_OIDC_CLIENTE (las mismas variables OIDC_* de `.env`) y, si no, con el directorio (LDAP_*). Los grupos
# de administración entran como administradores; los de auditoría, para consultar. Nadie más puede entrar: no
# hay cuenta local.
set -eu

# Autoridades para hablar con el proveedor: las del sistema y, si la hay, la de la organización.
autoridades() {
    cat /etc/ssl/certs/ca-certificates.crt > /tmp/autoridades.pem
    if [ -s /etc/ca-organizacion.crt ]; then cat /etc/ca-organizacion.crt >> /tmp/autoridades.pem; fi
}

# El valor de una clave de texto del documento de descubrimiento (JSON en una línea).
campo() {
    printf '%s' "$descubrimiento" | tr -d '\n' | sed -n "s/.*\"$1\" *: *\"\([^\"]*\)\".*/\1/p" | sed 's#\\/#/#g'
}

# Expresión JMESPath que comprueba si la reclamación de grupos contiene alguno de los de la lista.
contiene() { # <grupos separados por ;>
    printf '%s\n' "$1" | tr ';' '\n' | while IFS= read -r g; do
        g=$(printf '%s' "$g" | sed "s/^ *//; s/ *$//; s/'/\\\\'/g")
        [ -n "$g" ] && printf "contains(\"%s\"[*], '%s')\n" "$reclamacion_grupos" "$g"
    done | sed ':a; N; $!ba; s/\n/ || /g'
}

if [ -n "${GRAFANA_OIDC_CLIENTE:-}" ]; then
    : "${OIDC_EMISOR:?GRAFANA_OIDC_CLIENTE necesita OIDC_EMISOR}"
    autoridades
    emisor=${OIDC_EMISOR%/}
    # curl lleva siempre los nombres *.localhost a 127.0.0.1; el Keycloak de desarrollo se llama así y está en
    # otro contenedor: se usa la dirección que da el DNS de los contenedores.
    resolver=""
    equipo=${emisor#*://}
    equipo=${equipo%%/*}
    case ${equipo%:*} in
        *.localhost)
            puerto=${equipo##*:}
            [ "$puerto" = "$equipo" ] && puerto=80
            ip=$(getent hosts "${equipo%:*}" | cut -d' ' -f1 | head -n1)
            [ -n "$ip" ] && resolver="--resolve ${equipo%:*}:$puerto:$ip"
            ;;
    esac
    # shellcheck disable=SC2086
    if ! descubrimiento=$(curl --fail --silent --show-error --max-time 10 --cacert /tmp/autoridades.pem \
        $resolver "$emisor/.well-known/openid-configuration"); then
        echo "No se puede leer la configuración del proveedor OpenID Connect en $emisor" >&2
        exit 1
    fi
    reclamacion_grupos=${OIDC_RECLAMACION_GRUPOS:-groups}
    administracion=$(contiene "${OIDC_GRUPOS_ADMINISTRADOR:-}")
    auditoria=$(contiene "${OIDC_GRUPOS_AUDITOR:-}")
    if [ -z "$administracion$auditoria" ]; then
        echo "Falta indicar qué grupos entran en Grafana: OIDC_GRUPOS_ADMINISTRADOR u OIDC_GRUPOS_AUDITOR" >&2
        exit 1
    fi
    papel=""
    [ -n "$administracion" ] && papel="($administracion) && 'GrafanaAdmin'"
    [ -n "$auditoria" ] && papel="${papel:+$papel || }($auditoria) && 'Viewer'"

    if [ -n "${GRAFANA_OIDC_SECRETO_FILE:-}" ]; then
        export GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET__FILE=$GRAFANA_OIDC_SECRETO_FILE
    else
        export GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET="${GRAFANA_OIDC_SECRETO:?falta GRAFANA_OIDC_SECRETO}"
    fi
    export GF_AUTH_LDAP_ENABLED=false
    export GF_AUTH_GENERIC_OAUTH_ENABLED=true
    export GF_AUTH_GENERIC_OAUTH_NAME="la cuenta de la organización"
    export GF_AUTH_GENERIC_OAUTH_CLIENT_ID=$GRAFANA_OIDC_CLIENTE
    export GF_AUTH_GENERIC_OAUTH_SCOPES="openid profile email ${OIDC_AMBITOS:-}"
    export GF_AUTH_GENERIC_OAUTH_AUTH_URL="$(campo authorization_endpoint)"
    export GF_AUTH_GENERIC_OAUTH_TOKEN_URL="$(campo token_endpoint)"
    export GF_AUTH_GENERIC_OAUTH_API_URL="$(campo userinfo_endpoint)"
    export GF_AUTH_GENERIC_OAUTH_USE_PKCE=true
    export GF_AUTH_GENERIC_OAUTH_TLS_CLIENT_CA=/tmp/autoridades.pem
    export GF_AUTH_GENERIC_OAUTH_LOGIN_ATTRIBUTE_PATH="\"${OIDC_RECLAMACION_USUARIO:-preferred_username}\""
    export GF_AUTH_GENERIC_OAUTH_EMAIL_ATTRIBUTE_PATH=email
    export GF_AUTH_GENERIC_OAUTH_NAME_ATTRIBUTE_PATH=name
    export GF_AUTH_GENERIC_OAUTH_GROUPS_ATTRIBUTE_PATH="\"$reclamacion_grupos\""
    export GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_PATH="$papel"
    export GF_AUTH_GENERIC_OAUTH_ROLE_ATTRIBUTE_STRICT=true # sin uno de esos grupos, no entra
    export GF_AUTH_GENERIC_OAUTH_ALLOW_ASSIGN_GRAFANA_ADMIN=true
    export GF_AUTH_GENERIC_OAUTH_ALLOW_SIGN_UP=true
    export GF_AUTH_OAUTH_AUTO_LOGIN=true # es la única forma de entrar
    # Enlaza por el correo las cuentas que ya había creado el directorio: si no, Grafana no puede crearlas
    # («unable to create user»). El papel se calcula en cada entrada con los grupos, así que el correo no da
    # más permisos que los propios.
    export GF_AUTH_OAUTH_ALLOW_INSECURE_EMAIL_LOOKUP=true
    # Al salir, también del proveedor.
    if fin=$(campo end_session_endpoint) && [ -n "$fin" ]; then
        vuelta=$(printf '%s' "${GF_SERVER_ROOT_URL%/}/login" | sed 's/:/%3A/g; s#/#%2F#g')
        export GF_AUTH_SIGNOUT_REDIRECT_URL="$fin?client_id=$GRAFANA_OIDC_CLIENTE&post_logout_redirect_uri=$vuelta"
    fi
    exec /run.sh "$@"
fi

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
    echo "Sin LDAP_SERVIDOR ni GRAFANA_OIDC_CLIENTE nadie puede entrar en Grafana: indica uno de los dos en .env." >&2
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
