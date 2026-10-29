"""probes.route against real sockets: a TLS server and a plain one on loopback."""

import datetime
import socket
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from infrastructure import probes


def _certificate(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "hello.test")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1)
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    cert_path, key_path = tmp_path / "c.pem", tmp_path / "k.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path


def _serve(answer: bytes, tls_files=None) -> int:
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    context = None
    if tls_files:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*tls_files)

    def run():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            try:
                if context:
                    conn = context.wrap_socket(conn, server_side=True)
                conn.recv(4096)
                conn.sendall(answer)
            except OSError:
                pass
            finally:
                conn.close()
    threading.Thread(target=run, daemon=True).start()
    return port


@pytest.fixture
def ingress(tmp_path):
    def start(https_status=200, location=None):
        tls = _serve(f"HTTP/1.1 {https_status} X\r\nContent-Length: 0\r\n\r\n".encode(),
                     _certificate(tmp_path))
        where = location or f"https://hello.test:{tls}/"
        plain = _serve(f"HTTP/1.1 308 Permanent Redirect\r\nLocation: {where}\r\n"
                       f"Content-Length: 0\r\n\r\n".encode())
        return tls, plain
    return start


def test_a_route_that_answers_and_redirects_with_its_port_passes(ingress):
    tls, plain = ingress()
    state, detail = probes.route("127.0.0.1", tls, plain, "hello.test")
    assert state == probes.PASS, detail


def test_a_redirect_that_drops_the_port_fails(ingress):
    # What caddy's automatic redirect did with https_port 9443 (measured 2026-10-13).
    tls, plain = ingress(location="https://hello.test/")
    state, detail = probes.route("127.0.0.1", tls, plain, "hello.test")
    assert state == probes.FAIL and "not to https://hello.test:" in detail


def test_a_bad_gateway_fails(ingress):
    tls, plain = ingress(https_status=502)
    state, detail = probes.route("127.0.0.1", tls, plain, "hello.test")
    assert state == probes.FAIL and "502" in detail


def test_nothing_listening_fails():
    closed = socket.create_server(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    state, detail = probes.route("127.0.0.1", port, port, "hello.test")
    assert state == probes.FAIL and "refused" in detail
