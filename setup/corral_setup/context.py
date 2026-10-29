"""What every step needs: the host, the operator, the answers, and where things go."""

from dataclasses import dataclass, field

ETC = "/etc/corral"
ENV_FILE = f"{ETC}/corral.env"
KEYTAB = f"{ETC}/http.keytab"
TLS_DIR = f"{ETC}/tls"
PUBLIC_CA = "/usr/local/share/ca-certificates/corral-ca.crt"   # readable by every user
CLIENT_CERT = f"{ETC}/incus-client.crt"
CLIENT_KEY = f"{ETC}/incus-client.key"          # removed once the cluster is registered
SETUP_RECORD = f"{ETC}/setup.json"
MANAGE = "/usr/sbin/corral-manage"
PANEL_PORT = 7443
INGRESS_PORTS = (9080, 9443)                   # ADR 0007 defaults
STACK_NETWORK = "incusbr0"                     # the bridge setup creates or finds (ADR 0008)
SERVICES = ("corral.service", "corral-worker.service")

INCUS_PACKAGE_VERSION = "1:7.5.1-ubuntu26.04-202610120541"   # the LAN server's (PLAN 0)
ZABBLY_KEY_URL = "https://pkgs.zabbly.com/key.asc"
ZABBLY_KEY_FINGERPRINT = "4EFC590696CB15B87C73A3AD82CC8797C838DCFD"   # measured 2026-10-12


@dataclass
class Context:
    host: object
    console: object
    domain: str
    realm: str
    admin_user: str
    password_source: object     # str() asks for the password, only when it is needed
    member_address: str
    member_name: str
    pool: dict                  # {"name", "kind": existing|loop|disk, "size"?, "disk"?}
    pam_krb5: bool
    harden_root: bool
    installed: list = field(default_factory=list)   # packages setup itself installed
    backing_dir_pool: str | None = None

    @property
    def admin_password(self) -> str:
        return str(self.password_source)

    @property
    def panel_fqdn(self) -> str:
        return f"corral.{self.domain}"

    @property
    def service_principal(self) -> str:
        return f"HTTP/{self.panel_fqdn}@{self.realm}"

    @property
    def admin_principal(self) -> str:
        return f"{self.admin_user}@{self.realm}"
