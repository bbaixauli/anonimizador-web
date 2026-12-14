#!/bin/sh
# El certificado se crea en cada arranque. Solo la parte pública sale del contenedor.
# No incluye `localhost` porque libldap lo sustituye por el nombre del equipo.
set -e
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=ldap \
    -addext subjectAltName=DNS:ldap,IP:127.0.0.1 \
    -keyout /etc/openldap/tls.key -out /etc/openldap/tls.crt 2>/dev/null
chown ldap /etc/openldap/tls.key
mkdir -p /certificados
cp /etc/openldap/tls.crt /certificados/ldap.crt
exec slapd -d stats -u ldap -g ldap -f /etc/openldap/slapd.conf -h "ldap:/// ldaps:///"
