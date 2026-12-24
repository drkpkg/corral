"""
Registering the cluster (ADR 0001, ADR 0002): one cluster, reached with corral's client
certificate, its server certificate pinned after the operator confirmed its fingerprint.
"""

import hashlib
import ssl
from urllib.parse import urlsplit

from domains.cluster.connection import build_client, incus_for
from domains.cluster.models import Cluster
from domains.ingress.routes import TLS_MODES
from infrastructure.database import db
from infrastructure.incus import (
    CertificateMismatch,
    IncusError,
    IncusUnreachable,
    NotFound,
    extensions,
    probe_server_certificate,
)
from infrastructure.incus.ownership import ROLE_KEY
from shared.encryption import encrypt
from shared.problem_details import ProblemDetailError


def fingerprint(pem: str) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def _check_address(address: str) -> str:
    parts = urlsplit(address)
    if parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/"):
        raise ProblemDetailError(422, "Invalid address",
                                 f"{address!r}: expected https://<host>:<port>")
    return f"https://{parts.netloc}"


def probe(address: str) -> dict:
    """The certificate `address` presents, untrusted, for the operator to confirm."""
    address = _check_address(address)
    try:
        pem = probe_server_certificate(address)
    except OSError as error:
        raise ProblemDetailError(502, "Unreachable", f"{address}: {type(error).__name__}") from None
    return {"address": address, "certificate": pem, "sha256": fingerprint(pem)}


def register(*, name: str, addresses: list[str], server_cert: str, client_cert: str,
             client_key: str, domain: str | None, principal: str,
             stack_pool: str | None = None, stack_network: str | None = None) -> Cluster:
    if db.session.execute(db.select(Cluster)).scalar_one_or_none() is not None:
        raise ProblemDetailError(409, "A cluster is already registered",
                                 "corral manages exactly one cluster (ADR 0001).")
    if not addresses:
        raise ProblemDetailError(422, "No address", "At least one member address.")
    addresses = [_check_address(a) for a in addresses]
    try:
        fingerprint(server_cert)
    except ValueError:
        raise ProblemDetailError(422, "Invalid server certificate", "Expected PEM.") from None

    try:
        with build_client(addresses, server_cert, client_cert, client_key) as incus:
            server = incus.server()
            members = incus.members() if server.get("auth") == "trusted" else []
    except CertificateMismatch as error:
        raise ProblemDetailError(422, "Certificate mismatch", str(error)) from None
    except IncusUnreachable as error:
        raise ProblemDetailError(502, "Unreachable", str(error)) from None
    except ssl.SSLError:
        raise ProblemDetailError(422, "Invalid client certificate or key",
                                 "The certificate and key do not load as a pair.") from None
    if server.get("auth") != "trusted":
        raise ProblemDetailError(422, "Client certificate not trusted",
                                 "Add corral's certificate to the cluster's trust store "
                                 "(a trust token made on a member).")
    lacking = extensions.missing(server)
    if lacking:
        version = server.get("environment", {}).get("server_version", "unknown")
        raise ProblemDetailError(422, "Incus lacks API extensions corral needs",
                                 f"Incus {version} has no {', '.join(lacking)} (ADR 0002, "
                                 f"\"Versions\").")
    if not server.get("environment", {}).get("server_clustered"):
        raise ProblemDetailError(422, "Not a cluster",
                                 "corral manages a cluster, even of one member (ADR 0001). "
                                 "Setup enables clustering (ADR 0010).")
    addresses = _with_member_urls(addresses, members)

    cluster = Cluster(name=name, addresses=addresses, server_cert=server_cert,
                      client_cert=client_cert, client_key_encrypted=encrypt(client_key),
                      domain=domain, stack_pool=stack_pool, stack_network=stack_network,
                      registered_by=principal)
    db.session.add(cluster)
    db.session.commit()
    return cluster


def _with_member_urls(addresses: list[str], members: list[dict]) -> list[str]:
    known = list(addresses)
    for member in members:
        url = member.get("url")
        if url and url not in known:
            known.append(url)
    return known


def learn_addresses(cluster: Cluster, members: list[dict]) -> None:
    """A member that joined after registration becomes an address to fail over to (ADR 0001).
    Addresses are only added; one that stops answering is skipped by the client's failover."""
    known = _with_member_urls(cluster.addresses, members)
    if known != list(cluster.addresses):
        cluster.addresses = known
        db.session.commit()


def describe(cluster: Cluster) -> dict:
    """What the API shows about the registration. Never the key."""
    return {
        "name": cluster.name, "addresses": cluster.addresses,
        "server_certificate_sha256": fingerprint(cluster.server_cert),
        "client_certificate_sha256": fingerprint(cluster.client_cert),
        "domain": cluster.domain,
        "stack_pool": cluster.stack_pool, "stack_network": cluster.stack_network,
        "ingress_tls": cluster.ingress_tls,
        "ingress": {"http_port": cluster.ingress_http_port,
                    "https_port": cluster.ingress_https_port},
        "registered_by": cluster.registered_by,
        "registered_at": cluster.registered_at.isoformat(),
    }


def update_settings(cluster: Cluster, changes: dict) -> Cluster:
    """The stack pool and the stack network (ADR 0014), checked against Incus before they are
    stored, and the ingress TLS mode (ADR 0007), stated and never inferred. The domain is not
    changed here: that is a plan of its own (PLAN 4.4, ADR 0013)."""
    unknown = sorted(set(changes) - {"stack_pool", "stack_network", "ingress_tls"})
    if unknown:
        raise ProblemDetailError(422, "Unknown settings", ", ".join(unknown))
    if "ingress_tls" in changes and changes["ingress_tls"] not in TLS_MODES:
        raise ProblemDetailError(422, "TLS mode not available",
                                 f"{changes['ingress_tls']!r}: the ingress builds "
                                 f"{', '.join(TLS_MODES)} for now; caddy, edge and tunnel "
                                 f"come later (ADR 0007)")
    if {"stack_pool", "stack_network"} & changes.keys():
        _check_in_incus(cluster, changes)
    for key, value in changes.items():
        setattr(cluster, key, value)
    db.session.commit()
    return cluster


def _check_in_incus(cluster: Cluster, changes: dict) -> None:
    with incus_for(cluster) as incus:
        try:
            if "stack_pool" in changes:
                names = {p["name"] for p in incus.pools()}
                if changes["stack_pool"] not in names:
                    raise ProblemDetailError(422, "No such pool",
                                             f"{changes['stack_pool']!r} is not a storage pool")
            if "stack_network" in changes:
                try:
                    network = incus.network(incus.scope("default"), changes["stack_network"])
                except NotFound:
                    raise ProblemDetailError(422, "No such network",
                                             f"{changes['stack_network']!r} is not a network "
                                             f"in project default") from None
                if network.data.get("type") != "bridge" or not network.data.get("managed"):
                    raise ProblemDetailError(422, "Not a managed bridge",
                                             f"{changes['stack_network']} is "
                                             f"{network.data.get('type')}, managed="
                                             f"{network.data.get('managed')}")
                if network.config.get(ROLE_KEY):
                    raise ProblemDetailError(422, "Not a network for stacks",
                                             f"corral keeps {changes['stack_network']} for the "
                                             f"copies that backups are verified in (ADR 0020)")
        except (IncusError, IncusUnreachable) as error:
            raise ProblemDetailError(502, "Incus could not be read", str(error)) from None
