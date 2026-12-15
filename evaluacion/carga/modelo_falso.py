"""Servidor compatible con la API de chat de OpenAI que simula el modelo de detección.

Solo para la prueba de carga: responde tras `LATENCIA` segundos con los nombres de `NOMBRES` que aparecen en el
fragmento, como haría un modelo real con los documentos generados por `carga.py`. Solo usa la biblioteca
estándar, para poder ejecutarlo en cualquier imagen de Python:

    python modelo_falso.py            # escucha en el puerto 8080
"""

import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LATENCIA = float(os.environ.get("LATENCIA", "1.5"))
NOMBRES = ["Lucía Fernández Gil", "Martín Ortega Ruiz", "Carmen Vidal Soler", "Jorge Navarro Peña"]


class Manejador(BaseHTTPRequestHandler):
    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        texto = " ".join(m.get("content", "") for m in cuerpo.get("messages", []) if m.get("role") == "user")
        time.sleep(LATENCIA)
        entidades = [{"infotipo": "PERSONA", "texto": n} for n in NOMBRES if re.search(re.escape(n), texto)]
        respuesta = {
            "choices": [
                {
                    "message": {"role": "assistant", "content": json.dumps({"entidades": entidades})},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": len(texto) // 4 + 400, "completion_tokens": 20 + 15 * len(entidades)},
        }
        datos = json.dumps(respuesta).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PUERTO", "8080"))), Manejador).serve_forever()
