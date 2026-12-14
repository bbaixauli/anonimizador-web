# Servidor LDAP de prueba con usuarios ficticios. Los datos se recrean con la imagen.
FROM alpine:3
RUN apk add --no-cache openldap openldap-back-mdb openldap-overlay-memberof openldap-clients openssl
COPY arranque.sh /arranque.sh
COPY slapd.conf /etc/openldap/slapd.conf
COPY datos.ldif /tmp/datos.ldif
RUN mkdir -p /var/lib/openldap/prueba /run/openldap \
    && slapadd -f /etc/openldap/slapd.conf -l /tmp/datos.ldif \
    && chown -R ldap:ldap /var/lib/openldap /run/openldap
EXPOSE 389 636
CMD ["sh", "/arranque.sh"]
