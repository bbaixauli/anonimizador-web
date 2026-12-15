"""Conexiones salientes en una red corporativa: proxy, autoridad de certificación propia y causa de los fallos."""

import datetime
import http.server
import ipaddress
import socket
import ssl
import threading

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from motor import red


class Respuesta(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.peticiones.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


@pytest.fixture
def servidor():
    """Servidor HTTP local. Hace también de proxy: anota la ruta de cada petición, que en un proxy es la URL."""
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Respuesta)
    s.peticiones = []
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s
    s.shutdown()
    s.server_close()


def _certificados(carpeta, identificador: bool):
    """Una autoridad propia y un certificado de servidor para 127.0.0.1 firmado por ella. Sin `identificador`, el
    del servidor no lleva el de la clave de la autoridad, como los de muchas autoridades internas."""
    ahora = datetime.datetime.now(datetime.UTC)

    def emitir(nombre, clave, emisor, clave_emisor, ca):
        constructor = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, nombre)]))
            .issuer_name(emisor)
            .public_key(clave.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(ahora - datetime.timedelta(minutes=5))
            .not_valid_after(ahora + datetime.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        )
        if ca:
            constructor = constructor.add_extension(
                x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True
            ).add_extension(x509.SubjectKeyIdentifier.from_public_key(clave.public_key()), critical=False)
        else:
            constructor = constructor.add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False,
            )
            if identificador:
                constructor = constructor.add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(clave_emisor.public_key()),
                    critical=False,
                )
        return constructor.sign(clave_emisor, hashes.SHA256())

    clave_ca, clave = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    nombre_ca = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CA de la organización")])
    ca = emitir("CA de la organización", clave_ca, nombre_ca, clave_ca, True)
    propio = emitir("127.0.0.1", clave, ca.subject, clave_ca, False)
    pem = serialization.Encoding.PEM
    (carpeta / "ca.crt").write_bytes(ca.public_bytes(pem))
    (carpeta / "servidor.crt").write_bytes(propio.public_bytes(pem))
    (carpeta / "servidor.key").write_bytes(
        clave.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return carpeta / "ca.crt"


@pytest.fixture
def servidor_tls(tmp_path, request):
    autoridad = _certificados(tmp_path, getattr(request, "param", True))
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Respuesta)
    s.peticiones = []
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(tmp_path / "servidor.crt", tmp_path / "servidor.key")
    s.socket = contexto.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{s.server_port}", str(autoridad)
    s.shutdown()
    s.server_close()


@pytest.fixture
def sin_proxy(monkeypatch):
    for v in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(v, raising=False)
        monkeypatch.delenv(v.lower(), raising=False)


def _fallo(url, **kw) -> str:
    with red.cliente(timeout=5, **kw) as c, pytest.raises(httpx.TransportError) as e:
        c.get(url)
    return red.causa(e.value)


@pytest.mark.usefixtures("sin_proxy")
@pytest.mark.parametrize("servidor_tls", [True, False], ids=["completo", "sin_identificador"], indirect=True)
def test_la_autoridad_de_la_organizacion_se_anade_a_las_publicas(servidor_tls):
    url, autoridad = servidor_tls
    assert _fallo(url).startswith("certificado no válido")
    with red.cliente(autoridad, timeout=5) as c:
        assert c.get(url).status_code == 200
    assert red.contexto_tls().verify_flags & ssl.VERIFY_X509_STRICT  # solo con las públicas, estricto
    publicas = len(red.contexto_tls().get_ca_certs())
    assert len(red.contexto_tls(autoridad).get_ca_certs()) == publicas + 1


@pytest.mark.usefixtures("sin_proxy")
def test_causa_de_los_fallos_de_conexion():
    with socket.socket() as libre:
        libre.bind(("127.0.0.1", 0))
        puerto = libre.getsockname()[1]
    assert _fallo(f"http://127.0.0.1:{puerto}/") == "conexión rechazada"
    dns = httpx.ConnectError("[Errno -2] Name or service not known")
    dns.__cause__ = socket.gaierror(-2, "Name or service not known")
    assert red.causa(dns) == "no se encuentra el nombre del servidor (DNS)"
    assert red.causa(httpx.ConnectTimeout("")) == "tiempo agotado al conectar"
    assert red.causa(httpx.ReadTimeout("")) == "el servidor no responde a tiempo"


def test_la_causa_no_incluye_el_mensaje_ni_credenciales():
    assert red.causa(httpx.ConnectError("Bearer clave-secreta")) == "ConnectError"
    proxy = red.causa(
        httpx.ProxyError("http://ana:clave-secreta@proxy:3128 407 Proxy Authentication Required")
    )
    assert "clave-secreta" not in proxy and "ana" not in proxy and "407" in proxy


def test_usa_el_proxy_salvo_para_no_proxy(servidor, sin_proxy, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{servidor.server_port}")
    monkeypatch.setenv("NO_PROXY", "localhost,.interno.invalid")
    with red.cliente(timeout=5) as c:
        assert c.get("http://litellm.ejemplo.invalid/v1/models").status_code == 200
    assert servidor.peticiones == ["http://litellm.ejemplo.invalid/v1/models"]
    # Lo de NO_PROXY va directo, sin pasar por el proxy: aquí el nombre no existe.
    assert (
        _fallo("http://litellm.interno.invalid/v1/models") == "no se encuentra el nombre del servidor (DNS)"
    )
    assert len(servidor.peticiones) == 1
