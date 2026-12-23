"""Real servers for the backup targets' tests: FTP and FTPS in this process, S3 from
compose.dev.yaml."""

import datetime
import ipaddress
import threading
import time
import uuid

from botocore.exceptions import BotoCoreError
from botocore.session import Session
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler, TLS_FTPHandler
from pyftpdlib.servers import FTPServer

PASSWORD = "ftp-password-only-here"
S3 = {"endpoint": "http://127.0.0.1:57070", "region": "us-east-1", "access_key": "corral-dev",
      "secret_key": "corral-dev-only", "path_style": True, "allow_http": True}


def certificate(directory) -> tuple[str, str]:
    """(path of key and certificate, certificate in PEM), for 127.0.0.1."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ftp test")])
    now = datetime.datetime.now(datetime.UTC)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    pem = made.public_bytes(serialization.Encoding.PEM).decode()
    path = directory / "ftp.pem"
    path.write_text(pem + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode())
    return str(path), pem


class Ftp:
    def __init__(self, root, *, certfile=None, mlsd=True, permissions="elradfmwMT"):
        authorizer = DummyAuthorizer()
        authorizer.add_user("backup", PASSWORD, str(root), perm=permissions)
        base = TLS_FTPHandler if certfile else FTPHandler
        options = {"authorizer": authorizer}
        if certfile:
            options |= {"certfile": certfile, "tls_control_required": True,
                        "tls_data_required": True}
        if not mlsd:
            options["proto_cmds"] = {k: v for k, v in base.proto_cmds.items()
                                     if k not in ("MLSD", "MLST")}
        self.handler = type("Handler", (base,), options)
        self.server = FTPServer(("127.0.0.1", 0), self.handler)
        self.port = self.server.address[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop.is_set():
            self.server.serve_forever(timeout=0.02, blocking=False)

    def settings(self, **more) -> dict:
        return {"host": "127.0.0.1", "port": self.port, "user": "backup", "password": PASSWORD,
                **more}

    def stop(self):
        self._stop.set()
        self._thread.join(5)
        self.server.close_all()


def bucket() -> dict:
    """Settings for a new bucket on the development S3 server."""
    client = Session().create_client(
        "s3", endpoint_url=S3["endpoint"], region_name=S3["region"],
        aws_access_key_id=S3["access_key"], aws_secret_access_key=S3["secret_key"])
    name = f"corral-{uuid.uuid4().hex[:12]}"
    for attempt in range(20):
        try:
            client.create_bucket(Bucket=name)
            break
        except BotoCoreError:           # it has no health check to wait for
            if attempt == 19:
                raise
            time.sleep(0.5)
    client.close()
    return {**S3, "bucket": name}
