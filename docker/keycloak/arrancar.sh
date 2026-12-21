#!/bin/bash
# Prepara los valores del realm de plantilla (docker/keycloak/anonimizador.json) a partir de las variables de
# `.env`, las mismas que usan la aplicación y Grafana, y arranca Keycloak. El realm solo se importa la primera
# vez: después, los cambios se hacen en la consola de administración (ver docs/despliegue.md).
set -euo pipefail

# El valor de la variable, o el contenido de NOMBRE_FILE (secretos de Docker: compose.secretos.yaml).
leer() {
    local valor=${!1:-} fichero
    fichero=${1}_FILE
    fichero=${!fichero:-}
    if [[ -n $fichero ]]; then
        if [[ -n $valor ]]; then
            echo "$1 y ${1}_FILE: indica solo uno de los dos" >&2
            exit 1
        fi
        valor=$(<"$fichero")
    fi
    printf '%s' "$valor"
}

obligatoria() {
    local valor
    valor=$(leer "$1")
    if [[ -z $valor ]]; then
        echo "falta la variable de entorno $1 (perfil identidad)" >&2
        exit 1
    fi
    printf '%s' "$valor"
}

# Keycloak sustituye ${IDENTIDAD_*} en el JSON tal cual: se escapan las comillas y las barras.
valor() {
    local v=$2
    v=${v//$'\n'/}
    v=${v//\\/\\\\}
    v=${v//\"/\\\"}
    export "IDENTIDAD_$1=$v"
}

url_aplicacion=$(obligatoria URL_PUBLICA)
url_aplicacion=${url_aplicacion%/}
url_supervision=${URL_SUPERVISION:-$url_aplicacion/supervision/}
[[ $url_supervision == */ ]] || url_supervision=$url_supervision/

valor NOMBRE "${IDENTIDAD_TITULO:-Anonimizador}"
valor URL_APLICACION "$url_aplicacion"
valor URL_SUPERVISION "$url_supervision"
valor CLIENTE "${OIDC_CLIENTE:-anonimizador}"
valor SECRETO "$(obligatoria OIDC_SECRETO)"
# Sin Grafana con el proveedor (#162), un secreto al azar: el cliente existe, pero nadie lo puede usar.
secreto_grafana=$(leer GRAFANA_OIDC_SECRETO)
valor SECRETO_GRAFANA "${secreto_grafana:-$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')}"

servidor=$(obligatoria LDAP_SERVIDOR)
case $servidor in
    ldaps://* | ldap://*) ;;
    *) echo "LDAP_SERVIDOR debe empezar por ldaps:// o ldap://" >&2; exit 1 ;;
esac
starttls=false
if [[ ${LDAP_STARTTLS:-} == 1 ]]; then starttls=true; fi
valor LDAP_SERVIDOR "$servidor"
valor LDAP_STARTTLS "$starttls"
valor LDAP_USUARIO "$(obligatoria LDAP_USUARIO)"
valor LDAP_CLAVE "$(obligatoria LDAP_CLAVE)"
valor LDAP_BASE_USUARIOS "$(obligatoria LDAP_BASE_USUARIOS)"
valor LDAP_BASE_GRUPOS "$(obligatoria LDAP_BASE_GRUPOS)"
# Un filtro adicional de LDAP para las cuentas, sin el nombre: por ejemplo, (memberOf=cn=...). No es el
# LDAP_FILTRO_USUARIOS de la aplicación, que lleva %(user)s.
valor LDAP_FILTRO "${IDENTIDAD_FILTRO_USUARIOS:-}"
valor LDAP_ATRIBUTO_NOMBRE "${LDAP_ATRIBUTO_NOMBRE:-givenName}"
valor LDAP_ATRIBUTO_APELLIDOS "${LDAP_ATRIBUTO_APELLIDOS:-sn}"
valor LDAP_ATRIBUTO_CORREO "${LDAP_ATRIBUTO_CORREO:-mail}"

case ${IDENTIDAD_DIRECTORIO:-ad} in
    ad)
        valor LDAP_FABRICANTE ad
        valor LDAP_ATRIBUTO_USUARIO "${LDAP_ATRIBUTO_USUARIO:-sAMAccountName}"
        valor LDAP_ATRIBUTO_RDN cn
        valor LDAP_ATRIBUTO_UUID objectGUID
        valor LDAP_CLASES_USUARIO "person, organizationalPerson, user"
        valor LDAP_CLASES_GRUPO group
        if [[ ${LDAP_GRUPOS_ANIDADOS:-} == 1 ]]; then
            valor LDAP_ESTRATEGIA_GRUPOS LOAD_GROUPS_BY_MEMBER_ATTRIBUTE_RECURSIVELY
        else
            valor LDAP_ESTRATEGIA_GRUPOS LOAD_GROUPS_BY_MEMBER_ATTRIBUTE
        fi
        ;;
    openldap)
        valor LDAP_FABRICANTE other
        valor LDAP_ATRIBUTO_USUARIO "${LDAP_ATRIBUTO_USUARIO:-uid}"
        valor LDAP_ATRIBUTO_RDN "${LDAP_ATRIBUTO_USUARIO:-uid}"
        valor LDAP_ATRIBUTO_UUID entryUUID
        valor LDAP_CLASES_USUARIO inetOrgPerson
        valor LDAP_CLASES_GRUPO groupOfNames
        valor LDAP_ESTRATEGIA_GRUPOS LOAD_GROUPS_BY_MEMBER_ATTRIBUTE
        ;;
    *) echo "IDENTIDAD_DIRECTORIO debe ser ad u openldap" >&2; exit 1 ;;
esac

# La base de datos, en el PostgreSQL de la instalación (la crea `migrar`: nucleo/management/commands/permisos_bd.py).
KC_DB_PASSWORD=$(obligatoria KEYCLOAK_BD_CLAVE)
export KC_DB_PASSWORD
# Administrador temporal de la primera vez: después se crea uno propio y se borra (ver docs/despliegue.md).
if clave=$(leer IDENTIDAD_ADMIN_CLAVE) && [[ -n $clave ]]; then
    export KC_BOOTSTRAP_ADMIN_USERNAME=${IDENTIDAD_ADMIN:-admin} KC_BOOTSTRAP_ADMIN_PASSWORD=$clave
fi

# Autoridades en las que confiar, para LDAPS con la de la organización. Un fichero sin certificados se ignora.
confianza=()
for fichero in /etc/autoridades/*.crt /etc/autoridades/*/*.crt; do
    if [[ -f $fichero ]] && grep -q "BEGIN CERTIFICATE" "$fichero"; then confianza+=("$fichero"); fi
done
if ((${#confianza[@]})); then
    KC_TRUSTSTORE_PATHS=$(IFS=,; echo "${confianza[*]}")
    export KC_TRUSTSTORE_PATHS
fi

unset LDAP_CLAVE OIDC_SECRETO GRAFANA_OIDC_SECRETO KEYCLOAK_BD_CLAVE IDENTIDAD_ADMIN_CLAVE
exec /opt/keycloak/bin/kc.sh "$@"
