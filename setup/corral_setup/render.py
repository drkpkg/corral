"""
The files setup writes, as pure functions of its answers: tested without a host.
"""

import ipaddress
import json
import re

DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+"
                    r"[a-z][a-z0-9-]{0,61}[a-z0-9]$")
USER = re.compile(r"^[a-z_][a-z0-9_-]{0,30}$")
SIZE = re.compile(r"^\d+(KiB|MiB|GiB|TiB)$")


def check_domain(domain: str) -> list[str]:
    """Problems with a cluster domain (ADR 0013); warnings start with 'warning:'."""
    if not DOMAIN.match(domain or ""):
        return [f"{domain!r} is not a domain name (lowercase labels separated by dots)"]
    if domain == "local" or domain.endswith(".local"):
        return ["warning: .local is reserved for mDNS (RFC 6762). Clients with nss-mdns, macOS "
                "and iOS may never ask the LAN DNS for it. home.arpa (RFC 8375) avoids that."]
    return []


def check_user(name: str) -> list[str]:
    if not USER.match(name or ""):
        return [f"{name!r} is not a valid user name"]
    if name == "root":
        return ["root never signs in to corral (ADR 0011)"]
    return []


def realm_for(domain: str) -> str:
    return domain.upper()


def names(domain: str) -> dict:
    return {"panel": f"corral.{domain}", "kdc": f"kdc.{domain}"}


def krb5_conf(realm: str, domain: str) -> str:
    """For the host that runs the KDC (co-located): the KDC is reached on loopback, and names are
    never canonicalised through DNS (the service name is the one the client asked for)."""
    return f"""# Written by corral-setup (ADR 0011).
[libdefaults]
    default_realm = {realm}
    dns_lookup_kdc = false
    dns_lookup_realm = false
    rdns = false
    dns_canonicalize_hostname = false

[realms]
    {realm} = {{
        kdc = 127.0.0.1
        admin_server = 127.0.0.1
    }}

[domain_realm]
    .{domain} = {realm}
    {domain} = {realm}
"""


def redis_conf() -> str:
    return """# Written by corral-setup: corral's own Redis (ADR 0003). No TCP port: a unix socket
# in a directory only the corral user can enter. Sessions live here; nobody else may connect.
port 0
unixsocket /run/corral-redis/redis.sock
unixsocketperm 700
dir /var/lib/corral-redis
save 3600 1
appendonly no
"""


def corral_env(values: dict) -> str:
    order = ["CORRAL_ENV", "CORRAL_DATABASE_URL", "CORRAL_REDIS_URL", "CORRAL_SECRET_KEY",
             "CORRAL_ENCRYPTION_KEY", "CORRAL_KERBEROS_SERVICE", "CORRAL_KERBEROS_KEYTAB",
             "CORRAL_TLS_CERT", "CORRAL_TLS_KEY", "CORRAL_LISTEN", "CORRAL_LOG_LEVEL"]
    lines = ["# Written by corral-setup. Secrets: readable by root and corral only.", ""]
    lines += [f"{key}={values[key]}" for key in order if key in values]
    return "\n".join(lines) + "\n"


def parse_env(text: str) -> dict:
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def preseed(*, member: str, address: str, pool: dict, bridge_cidr: str) -> str:
    """A cluster of one (ADR 0001): cluster.https_address is always the real address, because a
    wildcard is refused for a cluster (PLAN 0.9)."""
    pool_config = {"size": pool["size"]} if pool["kind"] == "loop" else {"source": pool["disk"]}
    document = {
        "config": {"core.https_address": f"{address}:8443",
                   "cluster.https_address": f"{address}:8443"},
        "cluster": {"server_name": member, "enabled": True},
        "storage_pools": [{"name": pool["name"], "driver": "btrfs", "config": pool_config}],
        "networks": [{"name": "incusbr0", "type": "bridge",
                      "config": {"ipv4.address": bridge_cidr, "ipv4.nat": "true",
                                 "ipv6.address": "none"}}],
        "profiles": [{"name": "default", "devices": {
            "root": {"type": "disk", "path": "/", "pool": pool["name"]},
            "eth0": {"type": "nic", "name": "eth0", "network": "incusbr0"}}}],
    }
    return json.dumps(document, indent=2) + "\n"   # YAML is a superset of JSON


def dns_records(domain: str, realm: str, address: str) -> list[str]:
    n = names(domain)
    return [
        f"{n['panel']}.  A  {address}",
        f"{n['kdc']}.  A  {address}",
        f"_kerberos._udp.{domain}.  SRV  0 0 88 {n['kdc']}.",
        f"_kerberos._tcp.{domain}.  SRV  0 0 88 {n['kdc']}.",
        f"_kpasswd._udp.{domain}.  SRV  0 0 464 {n['kdc']}.",
        f"_kerberos.{domain}.  TXT  \"{realm}\"",
    ]


def dnsmasq_records(domain: str, realm: str, address: str) -> list[str]:
    """The same records in dnsmasq's syntax, for the LAN DNS of the first install (ADR 0013)."""
    n = names(domain)
    return [
        f"host-record={n['panel']},{address}",
        f"host-record={n['kdc']},{address}",
        f"srv-host=_kerberos._udp.{domain},{n['kdc']},88",
        f"srv-host=_kerberos._tcp.{domain},{n['kdc']},88",
        f"srv-host=_kpasswd._udp.{domain},{n['kdc']},464",
        f"txt-record=_kerberos.{domain},{realm}",
    ]


def sshd_no_root() -> str:
    return "# Written by corral-setup (ADR 0011, opt-in). Undo: delete this file, reload ssh.\n" \
           "PermitRootLogin no\n"


def is_ipv4(text: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(text), ipaddress.IPv4Address)
    except ValueError:
        return False


def listening_ports(ss_output: str) -> set[int]:
    """Ports in `ss -Hltn` output."""
    ports = set()
    for line in ss_output.splitlines():
        fields = line.split()
        if len(fields) >= 4 and ":" in fields[3]:
            port = fields[3].rsplit(":", 1)[1]
            if port.isdigit():
                ports.add(int(port))
    return ports


def proxy_ports(instances: list[dict]) -> dict[int, str]:
    """Ports that Incus proxy devices listen on, per instance: `edge` holding 80/443 on the LAN
    server is the case this exists for (ADR 0007)."""
    held = {}
    for instance in instances:
        devices = {**(instance.get("expanded_devices") or {}), **(instance.get("devices") or {})}
        for device in devices.values():
            if device.get("type") != "proxy":
                continue
            listen = device.get("listen", "")
            port = listen.rsplit(":", 1)[-1]
            if port.isdigit():
                held[int(port)] = instance.get("name", "?")
    return held


def kerberos_probe(stderr: str) -> str:
    """Whether a KDC answered, from `kinit <principal that does not exist>`: 'answered',
    'unreachable' or 'unknown'."""
    text = stderr.lower()
    if "not found in kerberos database" in text or "client not found" in text:
        return "answered"
    if "cannot contact any kdc" in text or "cannot find kdc" in text \
            or "cannot resolve" in text or "configuration file does not specify" in text:
        return "unreachable"
    return "unknown"


def empty_disk(lsblk_json: str, device: str) -> list[str]:
    """Why `device` is not an empty whole disk ([] when it is). setup never formats a disk that
    holds a filesystem or partitions (ADR 0010)."""
    data = json.loads(lsblk_json)
    for disk in data.get("blockdevices", []):
        if f"/dev/{disk.get('name')}" != device and disk.get("path") != device:
            continue
        problems = []
        if disk.get("type") != "disk":
            problems.append(f"{device} is a {disk.get('type')}, not a whole disk")
        if disk.get("fstype"):
            problems.append(f"{device} holds a {disk['fstype']} filesystem")
        if disk.get("children"):
            problems.append(f"{device} has partitions")
        if disk.get("mountpoints") and any(disk["mountpoints"]):
            problems.append(f"{device} is mounted")
        return problems
    return [f"{device} is not a disk on this host"]


def parse_ini_value(text: str, key: str) -> str | None:
    """The first `key = value` in an ini-like file such as krb5.conf."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        if name.strip() == key:
            return value.strip()
    return None


def kadm5_acl() -> str:
    return ("# Written by corral-setup. No remote administrators: corral administers the realm\n"
            "# with kadmin.local on this host. Users still change their own password (kpasswd).\n")


def overlapping_routes(cidr: str, ip_route_output: str) -> list[str]:
    """Routes on the host that overlap a bridge subnet. A bridge on a network the host already
    reaches cuts that network off (it happened in the lab, lab/make-gb-like.sh)."""
    bridge = ipaddress.ip_network(cidr, strict=False)
    hits = []
    for line in ip_route_output.splitlines():
        target = line.split()[0] if line.split() else ""
        if target == "default":
            continue
        try:
            network = ipaddress.ip_network(target, strict=False)
        except ValueError:
            continue
        if network.version == 4 and network.overlaps(bridge):
            hits.append(line.strip())
    return hits
