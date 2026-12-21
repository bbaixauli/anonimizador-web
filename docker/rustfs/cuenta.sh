#!/bin/sh
# Crea o actualiza, en el RustFS del compose (perfil almacen), la cuenta de la aplicación (ALMACEN_S3_CLAVE y
# ALMACEN_S3_SECRETO) con permiso solo sobre su bucket. Lo hace con la cuenta raíz (RUSTFS_RAIZ_CLAVE y
# RUSTFS_RAIZ_SECRETO), que la aplicación no conoce. Se puede repetir: así se cambia también el secreto.
set -eu

# El valor de la variable, o el contenido de NOMBRE_FILE (secretos de Docker: compose.secretos.yaml). Como la
# aplicación, toma una variable vacía como no indicada y no acepta las dos.
leer() {
    eval "valor=\${$1:-}"
    eval "fichero=\${$1_FILE:-}"
    if [ -n "$fichero" ]; then
        if [ -n "$valor" ]; then
            echo "$1 y $1_FILE: indica solo uno de los dos" >&2
            exit 1
        fi
        valor=$(cat "$fichero")
    fi
    printf '%s' "$valor"
}

raiz=$(leer RUSTFS_RAIZ_CLAVE)
raiz_secreto=$(leer RUSTFS_RAIZ_SECRETO)
clave=$(leer ALMACEN_S3_CLAVE)
secreto=$(leer ALMACEN_S3_SECRETO)
bucket=${ALMACEN_S3_BUCKET:-anonimizador}

if [ -z "$raiz" ] || [ "$raiz" = "$clave" ]; then
    echo "AVISO: la aplicación usa la cuenta raíz de RustFS. Indica RUSTFS_RAIZ_CLAVE y RUSTFS_RAIZ_SECRETO para que tenga una propia, limitada a su bucket."
    exit 0
fi
if [ -z "$clave" ] || [ -z "$secreto" ]; then
    echo "faltan ALMACEN_S3_CLAVE y ALMACEN_S3_SECRETO" >&2
    exit 1
fi

# Lo que hace la aplicación (trabajos/almacen.py): preparar el bucket y comprobar su configuración, y guardar,
# leer, listar y borrar objetos. No puede activar el versionado ni el bloqueo de objetos, ni borrar el bucket.
cat > /tmp/politica.json <<JSON
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "s3:CreateBucket", "s3:ListBucket", "s3:GetBucketLocation", "s3:GetBucketVersioning",
        "s3:GetBucketObjectLockConfiguration", "s3:GetLifecycleConfiguration", "s3:PutLifecycleConfiguration"
      ],
      "Resource": ["arn:aws:s3:::$bucket"]
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
      "Resource": ["arn:aws:s3:::$bucket/*"]
    }
  ]
}
JSON

rc alias set -q raiz http://rustfs:9000 "$raiz" "$raiz_secreto"
rc admin user add -q raiz "$clave" "$secreto"
rc admin policy create -q raiz anonimizador /tmp/politica.json
rc admin policy attach -q raiz anonimizador --user "$clave"
echo "Cuenta «$clave» de RustFS con permiso solo sobre el bucket «$bucket»"
