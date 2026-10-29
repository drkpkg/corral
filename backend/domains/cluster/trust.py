"""
The cluster's trust store (`/1.0/certificates`), read-only: who else may call Incus, and with
what limits. corral's own certificate is marked. A `restricted` certificate limits projects, not
verbs (ADR 0002), so every unrestricted client is root on every member.
"""

from cryptography import x509

from domains.cluster.connection import incus_for, registered_cluster
from domains.cluster.registration import fingerprint
from infrastructure.incus import IncusError, IncusUnreachable


def _expires(pem: str) -> str | None:
    try:
        return x509.load_pem_x509_certificate(pem.encode()).not_valid_after_utc.isoformat()
    except ValueError:
        return None


def listed() -> dict:
    cluster = registered_cluster()
    try:
        with incus_for(cluster) as incus:
            certificates = incus.certificates()
    except (IncusError, IncusUnreachable) as error:
        return {"status": "unknown", "reason": str(error), "certificates": []}
    ours = fingerprint(cluster.client_cert)
    shown = [{"name": c.get("name"), "type": c.get("type"), "fingerprint": c.get("fingerprint"),
              "description": c.get("description") or None,
              "restricted": bool(c.get("restricted")), "projects": c.get("projects") or [],
              "expires_at": _expires(c.get("certificate") or ""),
              "corral": c.get("fingerprint") == ours} for c in certificates]
    shown.sort(key=lambda c: (not c["corral"], c["type"] != "client", c["name"] or ""))
    return {"status": "ok", "certificates": shown}
