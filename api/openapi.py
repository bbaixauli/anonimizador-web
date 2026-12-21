"""Especificación OpenAPI 3.1 de la API de lotes."""

ERROR = {
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["codigo", "mensaje"],
            "properties": {
                "codigo": {"type": "string", "examples": ["ficheros_rechazados"]},
                "mensaje": {"type": "string"},
                "documentos": {
                    "type": "array",
                    "description": "Documentos rechazados, por su posición en el envío (desde 1).",
                    "items": {
                        "type": "object",
                        "properties": {
                            "posicion": {"type": "integer"},
                            "motivo": {"type": "string", "examples": ["tipo", "tamano", "cifrado", "virus"]},
                            "mensaje": {"type": "string"},
                        },
                    },
                },
                "limites": {
                    "type": "array",
                    "items": {"type": "string"},
                    "examples": [["usuario_documentos_dia"]],
                },
                "maximo": {"type": "integer"},
            },
        }
    },
}

DOCUMENTO = {
    "type": "object",
    "properties": {
        "posicion": {
            "type": "integer",
            "description": "Posición en el lote, desde 1. Da nombre al fichero del ZIP.",
        },
        "estado": {
            "type": "string",
            "enum": ["validando", "en_cola", "en_proceso", "terminado", "fallido", "rechazado", "cancelado"],
            "description": (
                "`validando`: se está comprobando el fichero (antivirus y análisis). `rechazado`: el fichero no se "
                "admite; `error` indica el motivo, como en la respuesta 400 de la creación. `cancelado`: no se ha "
                "procesado porque se ha cancelado el lote o se ha rechazado otro documento."
            ),
        },
        "progreso": {"type": "integer", "minimum": 0, "maximum": 100},
        "error": {
            "type": ["object", "null"],
            "properties": {"codigo": {"type": "string"}, "mensaje": {"type": "string"}},
        },
        "avisos": {"type": "array", "items": {"type": "string"}, "examples": [["ocr_baja_confianza"]]},
        "datos": {
            "type": "object",
            "additionalProperties": {"type": "integer"},
            "description": "Datos ocultados por tipo de dato.",
            "examples": [{"PERSONA": 3, "DNI": 1}],
        },
        "datos_restantes": {
            "type": "array",
            "description": (
                "Con el aviso `datos_restantes`: datos detectados que la verificación vuelve a encontrar en "
                "el resultado, y dónde. En lo leído con OCR puede ser un falso aviso. Contiene datos "
                "personales del documento."
            ),
            "items": {
                "type": "object",
                "properties": {
                    "dato": {"type": "string"},
                    "infotipo": {"type": "string"},
                    "lugares": {
                        "type": "array",
                        "items": {"type": "string"},
                        "examples": [["páginas", "imágenes"]],
                    },
                },
            },
        },
    },
}

LOTE = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "format": "uuid"},
        "estado": {
            "type": "string",
            "enum": [
                "validando",
                "en_cola",
                "en_proceso",
                "terminado",
                "parcial",
                "fallido",
                "rechazado",
                "cancelado",
                "caducado",
            ],
            "description": (
                "`validando`: se están comprobando los ficheros; después pasa a `en_cola` o, si alguno no se "
                "admite o se supera un límite de uso, a `rechazado` sin procesar ninguno (ver `motivo`)."
            ),
        },
        "motivo": {
            "type": ["object", "null"],
            "description": "Por qué se ha rechazado el lote.",
            "properties": {
                "codigo": {"type": "string", "enum": ["ficheros_rechazados", "limite_superado"]},
                "mensaje": {"type": "string"},
            },
        },
        "progreso": {"type": "integer", "minimum": 0, "maximum": 100},
        "creado": {"type": "string", "format": "date-time"},
        "terminado": {"type": ["string", "null"], "format": "date-time"},
        "caduca": {
            "type": ["string", "null"],
            "format": "date-time",
            "description": "Cuándo se borra el resultado.",
        },
        "documentos": {"type": "array", "items": DOCUMENTO},
        "avisos": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Límites superados en modo aviso.",
        },
    },
}


def _respuesta(descripcion, esquema=None, tipo="application/json"):
    r = {"description": descripcion}
    if esquema is not None:
        r["content"] = {tipo: {"schema": esquema}}
    return r


ERRORES = {
    "401": _respuesta("Falta el token, no existe, ha caducado o se ha revocado.", ERROR),
    "403": _respuesta(
        "Dirección no permitida, cuenta sin acceso a la aplicación o que debe volver a entrar en ella"
        " (`acceso_por_renovar`).",
        ERROR,
    ),
    "503": _respuesta(
        "La API no está activada (`api_desactivada`) o el almacenamiento de documentos no responde"
        " (`almacen_no_disponible`, con la cabecera `Retry-After`).",
        ERROR,
    ),
}


def especificacion(servidor: str) -> dict:
    lote_id = {"name": "id", "in": "path", "required": True, "schema": {"type": "string", "format": "uuid"}}
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Anonimizador: API de lotes",
            "version": "1",
            "description": (
                "Procesa lotes de documentos (PDF, Word (DOCX), PowerPoint (PPTX), Excel (XLSX), TXT, CSV, Markdown, JPG, PNG y TIFF) con la configuración fijada al crear el token: procedimiento, "
                "forma de sustitución, tipos de dato, excepciones, modo seguro y coherencia de seudónimos. Las "
                "peticiones solo envían los ficheros y no pueden cambiarla. Se aplican las mismas validaciones, "
                "verificación, límites de uso y plazos de borrado que en la aplicación web.\n\n"
                "Ejemplo:\n\n"
                "```sh\n"
                "curl -H 'Authorization: Bearer anon_…' -H 'Idempotency-Key: envio-2026-001' \\\n"
                "     -F ficheros=@uno.pdf -F ficheros=@dos.pdf " + servidor + "lotes/\n"
                "curl -H 'Authorization: Bearer anon_…' " + servidor + "lotes/<id>/\n"
                "curl -H 'Authorization: Bearer anon_…' -o lote.zip " + servidor + "lotes/<id>/zip/\n"
                "```"
            ),
        },
        "servers": [{"url": servidor}],
        "security": [{"token": []}],
        "components": {
            "securitySchemes": {
                "token": {"type": "http", "scheme": "bearer", "description": "Token creado en la aplicación."}
            },
            "schemas": {"Lote": LOTE, "Documento": DOCUMENTO, "Error": ERROR},
        },
        "paths": {
            "/lotes/": {
                "post": {
                    "summary": "Crear un lote",
                    "description": (
                        "Comprueba en la petición el tamaño y el formato de todos los ficheros: si alguno no se "
                        "admite, no se crea el lote y la respuesta indica cuáles por su posición. El antivirus y el "
                        "análisis de cada fichero se hacen después, sin esperar: el lote se crea en estado "
                        "`validando` (respuesta 202) y pasa a `en_cola` cuando se han comprobado todos. Si entonces "
                        "alguno no se admite, o se supera un límite de uso, el lote queda `rechazado` sin procesar "
                        "ninguno, con el motivo en `motivo` y en el `error` de cada documento. Si no hace falta "
                        "comprobar nada más (ficheros de texto sin antivirus), se crea directamente en cola (201). "
                        "Con la misma «Idempotency-Key», repetir la petición devuelve el lote ya creado en vez de "
                        "crear otro."
                    ),
                    "parameters": [
                        {
                            "name": "Idempotency-Key",
                            "in": "header",
                            "required": False,
                            "schema": {"type": "string", "maxLength": 100},
                        }
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "multipart/form-data": {
                                "schema": {
                                    "type": "object",
                                    "required": ["ficheros"],
                                    "properties": {
                                        "ficheros": {
                                            "type": "array",
                                            "items": {"type": "string", "format": "binary"},
                                        }
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "202": _respuesta(
                            "Lote creado: se están comprobando los ficheros.",
                            {"$ref": "#/components/schemas/Lote"},
                        ),
                        "201": _respuesta("Lote creado y en cola.", {"$ref": "#/components/schemas/Lote"}),
                        "200": _respuesta(
                            "Ya existía un lote con esa clave de idempotencia.",
                            {"$ref": "#/components/schemas/Lote"},
                        ),
                        "400": _respuesta("Ningún fichero, demasiados o alguno rechazado.", ERROR),
                        "429": _respuesta(
                            "Se supera un límite de uso (si ya se conocen las páginas; si no, el lote queda "
                            "`rechazado` al comprobarlas).",
                            ERROR,
                        ),
                        **ERRORES,
                    },
                }
            },
            "/lotes/{id}/": {
                "get": {
                    "summary": "Consultar el estado de un lote y de cada documento",
                    "parameters": [lote_id],
                    "responses": {
                        "200": _respuesta("Estado del lote.", {"$ref": "#/components/schemas/Lote"}),
                        "404": _respuesta("No existe o no se creó con este token.", ERROR),
                        **ERRORES,
                    },
                },
                "delete": {
                    "summary": "Cancelar el lote, si está en proceso, y borrar todos sus datos",
                    "parameters": [lote_id],
                    "responses": {
                        "204": _respuesta("Borrado."),
                        "404": _respuesta("No existe o no se creó con este token.", ERROR),
                        **ERRORES,
                    },
                },
            },
            "/lotes/{id}/zip/": {
                "get": {
                    "summary": "Descargar el ZIP con los documentos verificados y el informe",
                    "description": (
                        "Contiene «informe.csv», con el resultado de cada documento por su posición, y "
                        "«documento-NNN-anonimizado.pdf» (o «-pseudonimizado», con la extensión de su formato) de cada documento que ha superado "
                        "la verificación. No incluye la tabla de correspondencias."
                    ),
                    "parameters": [lote_id],
                    "responses": {
                        "200": _respuesta("ZIP.", {"type": "string", "format": "binary"}, "application/zip"),
                        "404": _respuesta(
                            "No existe o no se creó con este token, o su contenido ya no está disponible"
                            " (`contenido_perdido`).",
                            ERROR,
                        ),
                        "409": _respuesta(
                            "El lote sigue en proceso o ningún documento se ha verificado.", ERROR
                        ),
                        **ERRORES,
                    },
                }
            },
        },
    }
