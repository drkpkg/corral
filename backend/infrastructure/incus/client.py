"""
The only module that talks to Incus (ADR 0002): REST over HTTPS with corral's client
certificate, no CLI and no subprocess (make check-incus-boundary).

* **Project and target are injected here, once.** Project-scoped paths need a validated `Scope`
  (see scope.py). A caller cannot pass `project` or `target` itself, in params or in the path.
* **Destructive calls re-read the ownership keys** (ADR 0009) right before acting. Incus honours
  If-Match on PATCH (412 when stale) but ignores it on DELETE: an instance and a volume were both
  deleted with a stale ETag (measured 2026-10-12, lab/incus-api-probe.py). So config writes are
  atomic with the read, and deletes are a re-read immediately before the call.
* **Operations are waited with a timeout**, and the outcome comes from `metadata.status`, never
  from the HTTP status (operations.py).
* **Failover** moves to the next member address only when the connection could not be made, so
  nothing is sent twice. A request whose answer was lost raises IncusUnreachable: what Incus did is
  unknown.
* Request bodies are never logged or put into exceptions: they carry secrets (`environment.*`).
"""

import base64
import json
import logging
import os
import re
import ssl
import tempfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpcore
import httpx

from infrastructure.incus.errors import (
    CertificateMismatch,
    IncusError,
    IncusUnreachable,
    NotFound,
    OwnershipError,
    PreconditionFailed,
    ScopeError,
)
from infrastructure.incus.operations import Operation, OperationResult, Outcome, outcome_of
from infrastructure.incus.ownership import (
    PREFIX,
    ROLE_KEY,
    UNMANAGED,
    Owner,
    Unmanaged,
    check_owner,
    check_role,
    refuse_caller_keys,
)
from infrastructure.incus.scope import _MINT, Scope

log = logging.getLogger(__name__)

API = "/1.0"
PROJECT_SCOPED = re.compile(
    r"^/1\.0/(instances|images|profiles|networks|network-acls|network-zones)(/|$)"
    r"|^/1\.0/storage-pools/[^/]+/(volumes|buckets)(/|$)"
)
# The list of operations takes a project or none: a join token belongs to no project.
PROJECT_OPTIONAL = re.compile(r"^/1\.0/operations$")
_ERRORS = {404: NotFound, 412: PreconditionFailed}
LOG_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.log$")
_EXEC_LOG = re.compile(r"/1\.0/instances/([^/]+)/logs/exec-output/[\w.-]+")
_IDMAP = "volatile.idmap.last"      # how the files of a volume are shifted, as last applied
_IMPORT = "Restoring custom volume backup"     # what Incus calls the import of a custom volume


@dataclass(frozen=True)
class Resource:
    data: dict
    etag: str | None

    @property
    def config(self) -> dict:
        return self.data.get("config") or {}


@dataclass(frozen=True)
class JoinToken:
    name: str
    token: str          # a secret: shown once to the operator, never logged or stored
    expires_at: str


def _seg(name: str) -> str:
    return quote(name, safe="")


def _operation(found: dict) -> Operation:
    """An operation as Incus lists it."""
    return Operation(id=found["id"], path=f"{API}/operations/{_seg(found['id'])}",
                     description=found.get("description") or "",
                     resources=found.get("resources") or {}, metadata=found.get("metadata") or {},
                     location=found.get("location") or "")


def global_addresses(state: dict) -> list[str]:
    """The addresses an instance's state lists that another host could reach it by."""
    return [address["address"] for nic in (state.get("network") or {}).values()
            for address in nic.get("addresses") or []
            if address.get("scope") == "global" and address.get("address")]


def users(obj: dict) -> list[tuple[str, str, str]]:
    """(kind, name, project) of what Incus lists as using an object: `instances`, `profiles`..."""
    found = []
    for path in obj.get("used_by") or []:
        parts = urlsplit(path)
        kind, _, name = parts.path.removeprefix(f"{API}/").partition("/")
        found.append((kind, unquote(name), parse_qs(parts.query).get("project", ["default"])[0]))
    return found


class PortStream:
    """A connection to a port of an instance, through Incus. Used as a context manager."""

    def __init__(self, response: httpx.Response):
        self._response, self._stream = response, response.extensions["network_stream"]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def send(self, data: bytes, timeout: float) -> None:
        self._do(self._stream.write, data, timeout)

    def receive(self, limit: int, timeout: float) -> bytes:
        """What arrived, or nothing once the other side has closed."""
        return self._do(self._stream.read, limit, timeout)

    @staticmethod
    def _do(call, *args):
        """httpx gives this stream as httpcore has it, with httpcore's own errors."""
        try:
            return call(*args)
        except httpcore.TimeoutException:
            raise TimeoutError from None
        except httpcore.NetworkError as error:
            raise ConnectionError(type(error).__name__) from None

    def close(self) -> None:
        self._stream.close()
        self._response.close()


def _load_client_certificate(context: ssl.SSLContext, cert_pem: str, key_pem: str) -> None:
    """ssl loads a key only from a file. The file lives in a 0700 directory, is 0600, and is
    removed as soon as ssl has read it."""
    with tempfile.TemporaryDirectory(prefix="corral-incus-") as private:
        os.chmod(private, 0o700)
        cert_path, key_path = os.path.join(private, "c.pem"), os.path.join(private, "k.pem")
        for path, text in ((cert_path, cert_pem), (key_path, key_pem)):
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as handle:
                handle.write(text)
        context.load_cert_chain(cert_path, key_path)


def _text(response: httpx.Response, path: str) -> str:
    """A plain-text answer (a log), or the error it carries. Incus labels logs application/json
    whatever they hold, so only the status says whether it is an error."""
    if response.is_error:
        try:
            body = response.json()
        except ValueError:
            body = {}
        status = body.get("error_code") or response.status_code
        raise _ERRORS.get(status, IncusError)(status, body.get("error", response.text), "GET", path)
    return response.text


def probe_server_certificate(address: str, timeout: float = 10.0) -> str:
    """The PEM certificate a member presents, read without trusting it, for the operator to
    confirm by fingerprint before registering (trust on first use, never silently)."""
    from urllib.parse import urlsplit
    parts = urlsplit(address)
    host, port = parts.hostname, parts.port or 8443
    return ssl.get_server_certificate((host, port), timeout=timeout)



def disk_usage(device: dict | None) -> int | None:
    """A disk's `usage` from an instance's state, or None when Incus cannot measure it.

    Incus reports -1 for a root disk on a `dir` pool (measured on gb, 2026-10-13): unknown, not
    a size.
    """
    usage = (device or {}).get("usage")
    return usage if usage is not None and usage >= 0 else None


class IncusClient:
    def __init__(self, addresses: list[str], *, client_cert: str, client_key: str,
                 server_cert: str, timeout: float = 30.0, transport=None):
        """All three are PEM text. `client_key` usually comes decrypted from the database
        (shared/encryption.py) and is never written anywhere but a private temporary file that
        exists only while ssl loads it.

        `server_cert` is the PEM the cluster presents. It is pinned: the connection is trusted
        when the server shows exactly that certificate, whatever address it is reached by
        (Incus certificates name the host and loopback, not every address)."""
        if not addresses:
            raise ValueError("at least one member address")
        self._addresses = list(addresses)
        self._current = 0
        self._timeout = timeout
        self._ssl = None
        if transport is None:
            context = ssl.create_default_context(cadata=server_cert)
            context.check_hostname = False
            _load_client_certificate(context, client_cert, client_key)
            self._ssl = context
            self._http = httpx.Client(verify=context, timeout=timeout)
        else:
            self._http = httpx.Client(transport=transport, timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- transport -----------------------------------------------------------------------

    def _request(self, method: str, path: str, *, scope: Scope | None = None,
                 params: dict | None = None, json=None,
                 content: bytes | Iterable[bytes] | None = None,
                 headers: dict | None = None, timeout: float | None = None,
                 stream: bool = False, address: str | None = None) -> httpx.Response:
        """`stream=True` leaves the body unread: the caller reads it and closes the response.
        `address` sends the request to that member only, with no failover: another member
        would answer for itself. A `content` that is an iterator is sent as it is produced, and
        only with an `address`: it cannot be sent twice. What it raises goes on as it is, and
        the connection is closed with the request unfinished."""
        if "?" in path:
            raise ScopeError(f"query strings go in params, not in the path: {path}")
        params = dict(params or {})
        if {"project", "target"} & params.keys():
            raise ScopeError("project and target come from the Scope, not from params")
        if PROJECT_SCOPED.match(path):
            if scope is None or not (scope.project or scope.all_projects):
                raise ScopeError(f"{method} {path} is project-scoped and has no project Scope")
        elif scope is not None and (scope.project or scope.all_projects) \
                and not PROJECT_OPTIONAL.match(path):
            raise ScopeError(f"{method} {path} is not project-scoped; it takes a member Scope")
        if scope is not None:
            if scope.read_only and method != "GET":
                raise ScopeError(f"{method} {path}: an all-projects Scope is read-only")
            params.update(scope.params())

        if address is None:
            count = len(self._addresses)
            indexes = [(self._current + attempt) % count for attempt in range(count)]
            tries = [(index, self._addresses[index]) for index in indexes]
        else:
            tries = [(None, address)]
        for index, base in tries:
            url = base + path
            log.debug("incus %s %s", method, path)
            try:
                request = self._http.build_request(method, url, params=params, json=json,
                                                   content=content, headers=headers,
                                                   timeout=timeout or self._timeout)
                response = self._http.send(request, stream=stream)
            except httpx.ConnectError as error:
                if "CERTIFICATE_VERIFY_FAILED" in str(error):
                    raise CertificateMismatch(
                        f"{base} does not present the pinned certificate"
                    ) from None
                log.warning("incus member %s unreachable; trying the next", base)
                continue
            except httpx.ConnectTimeout:
                log.warning("incus member %s unreachable; trying the next", base)
                continue
            except httpx.HTTPError as error:
                lost = type(error).__name__
                raise IncusUnreachable(f"{method} {path}: the answer was lost ({lost}); "
                                       f"the outcome is unknown") from None
            if index is not None:
                self._current = index
            return response
        if address is not None:
            raise IncusUnreachable(f"{method} {path}: member {address} did not answer")
        raise IncusUnreachable(f"{method} {path}: no member answered")

    def _call(self, method: str, path: str, **kwargs):
        """Returns a Resource for a sync answer, an Operation for an async one; raises on error."""
        return self._answer(self._request(method, path, **kwargs), method, path)

    def _answer(self, response: httpx.Response, method: str, path: str):
        try:
            body = response.json()
        except ValueError:
            raise IncusError(response.status_code, "answer is not JSON", method, path) from None
        if body.get("type") == "error":
            status = body.get("error_code") or response.status_code
            raise _ERRORS.get(status, IncusError)(status, body.get("error", ""), method, path)
        if body.get("type") == "async":
            meta = body.get("metadata") or {}
            return Operation(id=meta.get("id", ""), path=body.get("operation", ""),
                             description=meta.get("description", ""),
                             resources=meta.get("resources") or {},
                             metadata=meta.get("metadata") or {})
        return Resource(data=body.get("metadata"), etag=response.headers.get("etag"))

    def _owned(self, kind: str, name: str, path: str, scope: Scope,
               owner: Owner | Unmanaged, *, exact: bool = False) -> Resource:
        resource = self._call("GET", path, scope=scope)
        check_owner(kind, name, resource.config, owner, exact=exact)
        return resource

    # -- cluster -------------------------------------------------------------------------

    def server(self) -> dict:
        return self._call("GET", API).data

    def server_config(self, member: Scope) -> dict:
        """The server keys one member holds for itself, `storage.backups_volume` among them."""
        return (self._call("GET", API, scope=member).data or {}).get("config") or {}

    def members(self) -> list[dict]:
        return self._call("GET", f"{API}/cluster/members", params={"recursion": 1}).data

    def _check_member(self, member: str) -> dict:
        try:
            return self._call("GET", f"{API}/cluster/members/{_seg(member)}").data
        except NotFound:
            raise ScopeError(f"cluster member {member!r} does not exist") from None

    def scope(self, project: str, target: str | None = None) -> Scope:
        """A Scope for `project` (and `target`), after checking that both exist."""
        try:
            self._call("GET", f"{API}/projects/{_seg(project)}")
        except NotFound:
            raise ScopeError(f"project {project!r} does not exist") from None
        if target is not None:
            self._check_member(target)
        return Scope(project=project, target=target, _token=_MINT)

    def member_scope(self, member: str) -> Scope:
        """A Scope for member-specific cluster objects (a pool on one member)."""
        self._check_member(member)
        return Scope(target=member, _token=_MINT)

    def all_projects(self, target: str | None = None) -> Scope:
        """A read-only Scope over every project, for the inventory."""
        if target is not None:
            self._check_member(target)
        return Scope(target=target, all_projects=True, _token=_MINT)

    def projects(self) -> list[dict]:
        return self._call("GET", f"{API}/projects", params={"recursion": 1}).data

    def metrics(self, member: Scope) -> str:
        """`/1.0/metrics` of one member, Prometheus text (domains/monitor/prometheus.py)."""
        response = self._request("GET", f"{API}/metrics", scope=member)
        if response.status_code >= 400:
            raise IncusError(response.status_code, response.text[:200], "GET", f"{API}/metrics")
        return response.text

    def resources(self, member: Scope) -> dict:
        """The member's hardware: CPU, memory, GPUs, NICs, disks, USB, PCI, system, load."""
        return self._call("GET", f"{API}/resources", scope=member).data or {}

    def member(self, name: str) -> Resource:
        return self._call("GET", f"{API}/cluster/members/{_seg(name)}")

    def cluster_groups(self) -> list[str]:
        return [g.rsplit("/", 1)[-1] for g in
                self._call("GET", f"{API}/cluster/groups").data or []]

    def update_member(self, name: str, *, description: str, roles: list[str],
                      failure_domain: str, groups: list[str], config: dict,
                      etag: str | None) -> None:
        """PUT the member's editable fields, atomically with the read that decided them
        (If-Match). `roles` carries the database roles as read: Incus keeps those itself."""
        body = {"description": description, "roles": roles, "failure_domain": failure_domain,
                "groups": groups, "config": config}
        headers = {"If-Match": etag} if etag else None
        self._call("PUT", f"{API}/cluster/members/{_seg(name)}", json=body, headers=headers)

    def change_member_state(self, name: str, action: str, mode: str | None = None) -> Operation:
        """`evacuate` (with a `mode`: stop, migrate, live-migrate) or `restore`."""
        if action not in ("evacuate", "restore"):
            raise ValueError(f"unknown member action {action!r}")
        body = {"action": action, **({"mode": mode} if mode else {})}
        return self._call("POST", f"{API}/cluster/members/{_seg(name)}/state", json=body)

    def cluster(self) -> dict:
        """`member_config`: the member-specific keys a joining member must state (a loop pool's
        `size` and `source`), each with an empty value."""
        return self._call("GET", f"{API}/cluster").data

    def config_metadata(self) -> dict:
        """Every config key this server knows, by entity and section: type, default, whether it
        applies live, and a description (`/1.0/metadata/configuration`)."""
        return (self._call("GET", f"{API}/metadata/configuration").data or {}).get("configs") or {}

    def certificates(self) -> list[dict]:
        """The trust store: every certificate that may call this cluster, and its limits."""
        return self._call("GET", f"{API}/certificates", params={"recursion": 1}).data or []

    # -- warnings ------------------------------------------------------------------------
    # What Incus noticed itself, across every project and member: a missing kernel module, a
    # network or pool that failed to start. `status` is new, acknowledged or resolved.

    def warnings(self) -> list[dict]:
        return self._call("GET", f"{API}/warnings", params={"recursion": 1}).data or []

    def acknowledge_warning(self, uuid: str) -> None:
        self._call("PATCH", f"{API}/warnings/{_seg(uuid)}", json={"status": "acknowledged"})

    # -- join tokens ---------------------------------------------------------------------
    # A join token is a running operation of class `token` (measured 2026-10-13): it lasts
    # `cluster.join_token_expiry` (3 h), a new token for the same name cancels the old one, and
    # revoking is deleting the operation. A name that is already a member is refused with 500.

    def create_join_token(self, name: str) -> JoinToken:
        operation = self._call("POST", f"{API}/cluster/members", json={"server_name": name})
        meta = operation.metadata
        # Field for field what `incus cluster add` prints: base64 of the JSON of
        # api.ClusterMemberJoinToken, in its field order.
        payload = {"server_name": meta["serverName"], "fingerprint": meta["fingerprint"],
                   "addresses": meta["addresses"], "secret": meta["secret"],
                   "expires_at": meta["expiresAt"]}
        token = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
        return JoinToken(name=meta["serverName"], token=token, expires_at=meta["expiresAt"])

    def _join_operations(self) -> list[dict]:
        listed = self._call("GET", f"{API}/operations", params={"recursion": 1}).data or {}
        return [op for op in listed.get("running") or []
                if op.get("class") == "token" and (op.get("metadata") or {}).get("serverName")]

    def join_tokens(self) -> list[dict]:
        """The pending joins: name and expiry, never the secret."""
        return [{"name": op["metadata"]["serverName"],
                 "expires_at": op["metadata"].get("expiresAt"),
                 "created_at": op.get("created_at")} for op in self._join_operations()]

    def revoke_join_token(self, name: str) -> bool:
        found = False
        for op in self._join_operations():
            if op["metadata"]["serverName"] == name:
                self._call("DELETE", f"{API}/operations/{_seg(op['id'])}")
                found = True
        return found

    # -- storage pools -------------------------------------------------------------------

    def pools(self) -> list[dict]:
        return self._call("GET", f"{API}/storage-pools", params={"recursion": 1}).data

    def pool(self, member: Scope, name: str) -> Resource:
        """The pool as one member sees it: `size` and `source` are member-specific."""
        return self._call("GET", f"{API}/storage-pools/{_seg(name)}", scope=member)

    def pool_resources(self, member: Scope, name: str) -> dict:
        return self._call("GET", f"{API}/storage-pools/{_seg(name)}/resources",
                          scope=member).data

    def set_pool_size(self, member: Scope, name: str, size: str, etag: str | None) -> None:
        """PATCH a loop-backed pool's `size` on one member, atomically with the read that
        decided it (If-Match). Incus refuses a shrink ("Pool cannot be shrunk")."""
        headers = {"If-Match": etag} if etag else None
        self._call("PATCH", f"{API}/storage-pools/{_seg(name)}", scope=member,
                   json={"config": {"size": size}}, headers=headers)

    # -- instances -----------------------------------------------------------------------

    def get_instance(self, scope: Scope, name: str) -> Resource:
        return self._call("GET", f"{API}/instances/{_seg(name)}", scope=scope)

    def find_instance(self, scope: Scope, name: str) -> Resource | None:
        try:
            return self.get_instance(scope, name)
        except NotFound:
            return None

    def list_instances(self, scope: Scope) -> list[dict]:
        instances = self._call("GET", f"{API}/instances", scope=scope,
                               params={"recursion": 1}).data or []
        # Incus ignores ?target= when listing instances (measured 2026-10-12), so filter here.
        if scope.target:
            instances = [i for i in instances if i.get("location") == scope.target]
        return instances

    def instances_with_state(self, scope: Scope) -> list[dict]:
        """Every instance with its live `state` (recursion=2): CPU nanoseconds, memory, network
        counters, processes, disk. Read fresh on every call, unlike /1.0/metrics, which Incus
        caches for about 8 s (measured 2026-10-13)."""
        instances = self._call("GET", f"{API}/instances", scope=scope,
                               params={"recursion": 2}).data or []
        if scope.target:
            instances = [i for i in instances if i.get("location") == scope.target]
        return instances

    def create_instance(self, scope: Scope, owner: Owner | Unmanaged, name: str, *,
                        source: dict, config: dict | None = None, devices: dict | None = None,
                        type_: str = "container", start: bool = False,
                        profiles: list[str] | None = None,
                        ephemeral: bool = False) -> Operation:
        """`ephemeral`: Incus deletes it when it stops, whoever or whatever stops it.

        `profiles=None` leaves Incus's default (the project's `default` profile); a list,
        even empty, is exactly the profiles the instance gets. With UNMANAGED the instance gets
        no `user.corral.*` key at all: it is made by hand, through corral (ADR 0017)."""
        config = dict(config or {})
        refuse_caller_keys(config)
        keys = {} if owner is UNMANAGED else owner.keys()
        body = {"name": name, "type": type_, "source": source,
                "config": {**config, **keys}, "devices": devices or {}, "start": start,
                "ephemeral": ephemeral}
        if profiles is not None:
            body["profiles"] = list(profiles)
        return self._call("POST", f"{API}/instances", scope=scope, json=body)

    def instance_state(self, scope: Scope, name: str) -> dict:
        """Status and addresses (`network.<nic>.addresses`)."""
        return self._call("GET", f"{API}/instances/{_seg(name)}/state", scope=scope).data

    def push_file(self, scope: Scope, owner: Owner | Unmanaged, name: str, path: str,
                  content: bytes, *,
                  mode: str = "0644", uid: int = 0, gid: int = 0) -> None:
        """Write one file into an instance through the files API (ADR 0002): the content travels
        in the body, never in argv. Works on a stopped container too."""
        instance = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, instance, scope, owner)
        headers = {"X-Incus-type": "file", "X-Incus-write": "overwrite", "X-Incus-mode": mode,
                   "X-Incus-uid": str(uid), "X-Incus-gid": str(gid),
                   "Content-Type": "application/octet-stream"}
        self._call("POST", f"{instance}/files", scope=scope, params={"path": path},
                   content=content, headers=headers)

    def read_file(self, scope: Scope, name: str, path: str) -> bytes | list[str] | None:
        """A file's bytes, a directory's entry names, or None when the path does not exist.
        Reading writes nothing, so it takes no owner."""
        response = self._request("GET", f"{API}/instances/{_seg(name)}/files", scope=scope,
                                 params={"path": path})
        if response.status_code == 404:
            return None
        if response.headers.get("x-incus-type") == "directory":
            body = response.json()
            return list(body.get("metadata") or [])
        if response.headers.get("content-type", "").startswith("application/json"):
            body = response.json()
            if body.get("type") == "error":
                status = body.get("error_code") or response.status_code
                if status == 404:
                    return None
                raise _ERRORS.get(status, IncusError)(status, body.get("error", ""), "GET",
                                                      f"{API}/instances/{name}/files")
        if response.status_code >= 400:
            raise IncusError(response.status_code, "file read failed", "GET",
                             f"{API}/instances/{name}/files")
        return response.content

    def delete_file(self, scope: Scope, owner: Owner | Unmanaged, name: str, path: str) -> None:
        instance = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, instance, scope, owner)
        try:
            self._call("DELETE", f"{instance}/files", scope=scope, params={"path": path})
        except NotFound:
            pass    # already gone: a delete converges

    def open_path(self, scope: Scope, name: str, path: str) -> httpx.Response | None:
        """A path inside the instance, its body unread (`iter_bytes()`, then `close()`), or None
        when it does not exist. The headers say what it is: `x-incus-type` (file, directory,
        symlink), `-mode`, `-uid`, `-gid`, and a file's `content-length` (measured on gb,
        2026-10-13). A directory's body is the JSON list of its entry names."""
        files = f"{API}/instances/{_seg(name)}/files"
        response = self._request("GET", files, scope=scope, params={"path": path}, stream=True)
        if response.status_code == 404:
            response.close()
            return None
        if response.is_error:
            response.read()
            response.close()
            _text(response, files)          # raises
        return response

    def stat_path(self, scope: Scope, name: str, path: str) -> dict | None:
        """What `open_path` says about a path, without reading a file's body; a directory with
        its entry names."""
        response = self.open_path(scope, name, path)
        if response is None:
            return None
        try:
            headers = response.headers
            kind = headers.get("x-incus-type", "file")
            length = headers.get("content-length")
            info = {"type": kind, "mode": headers.get("x-incus-mode"),
                    "uid": headers.get("x-incus-uid"), "gid": headers.get("x-incus-gid"),
                    "modified": headers.get("x-incus-modified"),
                    "size": int(length) if length and kind != "directory" else None}
            if kind == "directory":
                info["entries"] = sorted((json.loads(response.read()) or {}).get("metadata") or [])
            return info
        finally:
            response.close()

    def read_pseudo_file(self, scope: Scope, name: str, path: str,
                         limit: int = 65536) -> bytes | list[str] | None:
        """`read_file` for sysfs and procfs, whose stat size is not their length. Incus declares
        the stat size as Content-Length (4096 for a sysfs file), sends the real bytes and closes
        the connection (measured on gb, 2026-10-29), so the body ends short of what was
        declared: what arrived is the file."""
        response = self.open_path(scope, name, path)
        if response is None:
            return None
        try:
            if response.headers.get("x-incus-type") == "directory":
                return list((json.loads(response.read()) or {}).get("metadata") or [])
            received = bytearray()
            try:
                for chunk in response.iter_bytes():
                    received += chunk
                    if len(received) >= limit:
                        break
            except httpx.RemoteProtocolError:
                pass
            return bytes(received[:limit])
        finally:
            response.close()

    def exec_log(self, scope: Scope, path: str, limit: int = 4000) -> str:
        """The last `limit` bytes of the recorded stdout or stderr of an exec (`metadata.output`
        names the paths). Incus keeps all a command prints, whatever its size, so only the end
        is asked for, and no more than that is held."""
        if not _EXEC_LOG.fullmatch(path):
            raise ScopeError(f"not an exec output path: {path}")
        response = self._request("GET", path, scope=scope, stream=True,
                                 headers={"Range": f"bytes=-{limit}"})
        end = bytearray()
        try:
            if response.status_code >= 400:
                return ""
            for chunk in response.iter_bytes(1 << 16):
                end += chunk
                del end[:-limit]
        except httpx.HTTPError as error:
            raise IncusUnreachable(f"GET {path}: the answer was cut "
                                   f"({type(error).__name__})") from None
        finally:
            response.close()
        return end.decode(errors="replace")

    def delete_exec_log(self, scope: Scope, owner: Owner, name: str, path: str) -> None:
        """What an exec printed stays in the instance's volume until it is deleted."""
        match = _EXEC_LOG.fullmatch(path)
        if match is None or match[1] != _seg(name):
            raise ScopeError(f"not an exec output of {name}: {path}")
        self._owned("instance", name, f"{API}/instances/{_seg(name)}", scope, owner)
        try:
            self._call("DELETE", path, scope=scope)
        except NotFound:
            pass

    def exec(self, scope: Scope, owner: Owner, name: str, command: list[str], *,
             environment: dict | None = None) -> Operation:
        """Run a command in an instance, non-interactive. Wait on the operation: its metadata's
        `return` is the exit code. Values go in the body, never in argv on a host."""
        instance = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, instance, scope, owner)
        body = {"command": list(command), "environment": environment or {},
                "interactive": False, "wait-for-websocket": False, "record-output": True}
        return self._call("POST", f"{instance}/exec", scope=scope, json=body)

    def change_instance_state(self, scope: Scope, owner: Owner, name: str, action: str, *,
                              timeout: int | None = None, force: bool = False) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        body = {"action": action, "force": force}
        if timeout is not None:
            body["timeout"] = timeout
        return self._call("PUT", f"{path}/state", scope=scope, json=body)

    def update_instance_config(self, scope: Scope, owner: Owner, name: str,
                               config: dict) -> Operation | Resource:
        """PATCH config keys, atomically with the ownership read (If-Match)."""
        refuse_caller_keys(config)
        path = f"{API}/instances/{_seg(name)}"
        current = self._owned("instance", name, path, scope, owner)
        headers = {"If-Match": current.etag} if current.etag else None
        return self._call("PATCH", path, scope=scope, json={"config": config}, headers=headers)

    def delete_instance(self, scope: Scope, owner: Owner | Unmanaged, name: str) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("DELETE", path, scope=scope)

    def replace_instance_config(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                                set_: dict, unset: list[str]) -> Operation | Resource:
        """Set and unset config keys. PATCH cannot unset a key, so it is a PUT."""
        refuse_caller_keys(set_)
        refuse_caller_keys({key: "" for key in unset})

        def change(config, devices):
            config = {k: v for k, v in config.items() if k not in unset}
            return {**config, **set_}, devices
        return self._replace_instance(scope, owner, name, change)

    def replace_instance_devices(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                                 set_: dict, unset: list[str]) -> Operation | Resource:
        """Add, replace and remove the instance's own devices (not its profiles'): a device
        that is set replaces the one of that name whole."""
        def change(config, devices):
            devices = {k: v for k, v in devices.items() if k not in unset}
            return config, {**devices, **set_}
        return self._replace_instance(scope, owner, name, change)

    def _replace_instance(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                          change) -> Operation | Resource:
        """A PUT of the whole instance, atomically with the ownership read (If-Match). The
        `volatile.*` keys go back as they were read: a PUT without them deletes them, and Incus
        refuses that ("Volatile idmap keys can't be deleted by the user", measured 2026-10-13)."""
        path = f"{API}/instances/{_seg(name)}"
        current = self._owned("instance", name, path, scope, owner)
        data = current.data
        config, devices = change(dict(data.get("config") or {}), dict(data.get("devices") or {}))
        body = {"architecture": data.get("architecture"), "config": config,
                "devices": devices, "ephemeral": data.get("ephemeral", False),
                "profiles": data.get("profiles") or [], "description": data.get("description", "")}
        headers = {"If-Match": current.etag} if current.etag else None
        return self._call("PUT", path, scope=scope, json=body, headers=headers)

    def rename_instance(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                        new_name: str) -> Operation:
        """Incus refuses it while the instance runs (measured 2026-10-12, PLAN 0.10)."""
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("POST", path, scope=scope, json={"name": new_name})

    def move_instance(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                      destination: Scope) -> Operation:
        """Migrate a stopped instance to the member `destination` targets, with its snapshots.
        The ownership read goes through `scope`: the instance is not on the destination yet."""
        if destination.project != scope.project or not destination.target:
            raise ScopeError("a move names a member in the same project")
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("POST", path, scope=destination,
                          json={"name": name, "migration": True, "live": False})

    def copy_instance(self, scope: Scope, name: str, new_name: str,
                      destination: Scope) -> Operation:
        """Copy an unmanaged instance, without its snapshots, to `new_name` on the member
        `destination` targets. Only an unmanaged one: a copy keeps its source's config, so a
        stack's would carry that stack's keys (ADR 0009)."""
        if destination.project != scope.project:
            raise ScopeError("a copy stays in its project")
        source = self._owned("instance", name, f"{API}/instances/{_seg(name)}", scope, UNMANAGED)
        body = {"name": new_name, "type": source.data.get("type", "container"),
                "source": {"type": "copy", "source": name, "instance_only": True}}
        return self._call("POST", f"{API}/instances", scope=destination, json=body)

    def rebuild_instance(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                         source: dict) -> Operation:
        """Replace a stopped instance's root disk with a fresh `source` (an image, or
        `{"type": "none"}` for an empty one), keeping its name, config and devices."""
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("POST", f"{path}/rebuild", scope=scope, json={"source": source})

    def console_log(self, scope: Scope, name: str, limit: int = 65536) -> str:
        """What the instance printed to its console (for a container, its init's output). An empty
        log is an empty body (measured on gb, 2026-10-13)."""
        path = f"{API}/instances/{_seg(name)}/console"
        response = self._request("GET", path, scope=scope, params={"type": "log"})
        return _text(response, path)[-limit:]

    def instance_logs(self, scope: Scope, name: str) -> list[str]:
        """The names of the instance's log files (`lxc.log`, `qemu.log`). Only `*.log`: a
        generated config in the same directory would carry `environment.*` values, which are
        secrets."""
        paths = self._call("GET", f"{API}/instances/{_seg(name)}/logs", scope=scope).data or []
        names = (path.rsplit("/", 1)[-1] for path in paths)
        return sorted(n for n in names if LOG_NAME.match(n))

    def instance_log(self, scope: Scope, name: str, log_name: str, limit: int = 65536) -> str:
        if not LOG_NAME.match(log_name):
            raise ScopeError(f"not an instance log: {log_name}")
        path = f"{API}/instances/{_seg(name)}/logs/{_seg(log_name)}"
        response = self._request("GET", path, scope=scope)
        return _text(response, path)[-limit:]

    # -- snapshots -----------------------------------------------------------------------

    def snapshots(self, scope: Scope, name: str) -> list[dict]:
        return self._call("GET", f"{API}/instances/{_seg(name)}/snapshots", scope=scope,
                          params={"recursion": 1}).data or []

    def create_snapshot(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                        snapshot: str) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("POST", f"{path}/snapshots", scope=scope,
                          json={"name": snapshot, "stateful": False})

    def restore_snapshot(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                         snapshot: str) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        current = self._owned("instance", name, path, scope, owner)
        headers = {"If-Match": current.etag} if current.etag else None
        return self._call("PUT", path, scope=scope, json={"restore": snapshot}, headers=headers)

    def delete_snapshot(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                        snapshot: str) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("DELETE", f"{path}/snapshots/{_seg(snapshot)}", scope=scope)

    # -- backups -------------------------------------------------------------------------
    # A backup is a tarball of the instance (`backup.yaml` holds its whole config, secrets
    # included), kept on the member until `expires_at`.

    def backups(self, scope: Scope, name: str) -> list[dict]:
        return self._call("GET", f"{API}/instances/{_seg(name)}/backups", scope=scope,
                          params={"recursion": 1}).data or []

    def create_backup(self, scope: Scope, owner: Owner | Unmanaged, name: str, backup: str, *,
                      expires_at: str) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        body = {"name": backup, "expires_at": expires_at, "instance_only": False,
                "optimized_storage": False}
        return self._call("POST", f"{path}/backups", scope=scope, json=body)

    def delete_backup(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                      backup: str) -> Operation:
        path = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, path, scope, owner)
        return self._call("DELETE", f"{path}/backups/{_seg(backup)}", scope=scope)

    def export_backup(self, scope: Scope, name: str, backup: str) -> httpx.Response:
        """The backup's file, unread: iterate `iter_bytes()`, then `close()` it."""
        path = f"{API}/instances/{_seg(name)}/backups/{_seg(backup)}/export"
        response = self._request("GET", path, scope=scope, stream=True, timeout=3600)
        if response.is_error:
            response.read()
            response.close()
            _text(response, path)           # raises
        return response

    # -- interactive exec (the terminal) -------------------------------------------------

    def exec_interactive(self, scope: Scope, owner: Owner | Unmanaged, name: str,
                         command: list[str], *, width: int, height: int,
                         environment: dict | None = None) -> Operation:
        """An interactive exec waiting for its websockets: `metadata.fds` holds a secret for
        the data stream ("0") and one for the control stream ("control")."""
        instance = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, instance, scope, owner)
        body = {"command": list(command), "environment": environment or {},
                "interactive": True, "wait-for-websocket": True,
                "width": width, "height": height}
        return self._call("POST", f"{instance}/exec", scope=scope, json=body)

    def _websocket(self, address: str, path: str, query: str):
        """A websocket with corral's client certificate and the pinned server certificate."""
        from websockets.sync.client import connect
        if self._ssl is None:
            raise IncusError(0, "no TLS context: websockets need a real connection")
        base = address.replace("https://", "wss://", 1)
        return connect(f"{base}{path}?{query}", ssl=self._ssl, max_size=None, open_timeout=10,
                       server_hostname=None)

    def console_vga(self, scope: Scope, owner: Owner | Unmanaged, name: str, *, width: int,
                    height: int) -> Operation:
        """A running VM's graphical console: `metadata.fds` holds a secret for the SPICE stream
        ("0") and one for the control stream ("control")."""
        instance = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, instance, scope, owner)
        return self._call("POST", f"{instance}/console", scope=scope,
                          json={"type": "vga", "width": width, "height": height})

    def operation_websocket(self, operation: Operation, secret: str):
        """A websocket to an operation's stream, on the member that answered last: the operation
        lives there."""
        return self._websocket(self._addresses[self._current], f"{operation.path}/websocket",
                               f"secret={quote(secret, safe='')}")

    def events(self, types: list[str]):
        """A websocket of `/1.0/events` of these types, every project, from the first member that
        answers. Each message is one JSON event. Events missed while it was closed are not sent
        again: a reader that reconnects reads what it tracks afresh."""
        query = f"type={quote(','.join(types), safe=',')}&all-projects=true"
        for attempt in range(len(self._addresses)):
            index = (self._current + attempt) % len(self._addresses)
            try:
                stream = self._websocket(self._addresses[index], f"{API}/events", query)
            except ssl.SSLCertVerificationError:
                raise CertificateMismatch(
                    f"{self._addresses[index]} does not present the pinned certificate") from None
            except OSError:
                log.warning("incus member %s unreachable; trying the next",
                            self._addresses[index])
                continue
            self._current = index
            return stream
        raise IncusUnreachable("GET /1.0/events: no member answered")

    # -- networks ------------------------------------------------------------------------

    def network(self, scope: Scope, name: str) -> Resource:
        return self._call("GET", f"{API}/networks/{_seg(name)}", scope=scope)

    def networks(self, scope: Scope) -> list[dict]:
        return self._call("GET", f"{API}/networks", scope=scope,
                          params={"recursion": 1}).data or []

    def network_state(self, scope: Scope, name: str) -> dict:
        """An interface's state and byte counters (`counters.bytes_received`, `bytes_sent`)."""
        return self._call("GET", f"{API}/networks/{_seg(name)}/state", scope=scope).data or {}

    def network_leases(self, scope: Scope, name: str) -> list[dict]:
        """The bridge's DHCP leases, static reservations included (`type: static`)."""
        return self._call("GET", f"{API}/networks/{_seg(name)}/leases", scope=scope).data or []

    # What corral makes for itself: a network and its ACL, which no stack owns. `role` is in their
    # config, and a write to one without it is refused (ownership.check_role).

    def create_network(self, scope: Scope, name: str, role: str, *, config: dict,
                       description: str) -> None:
        """A managed bridge on every member: Incus takes one pending definition for each and then
        the network itself. One that was cut in between is `Pending` and holds no config; it is
        finished with the members it lacks."""
        refuse_caller_keys(config)
        found = self.find_network(scope, name)
        defined = set()
        if found is not None:
            if found.data.get("status") != "Pending" or found.config:
                check_role("network", name, found.config, role)
                return
            defined = set(found.data.get("locations") or [])
        for member in self.members():
            if member["server_name"] not in defined:
                target = Scope(project=scope.project, target=member["server_name"], _token=_MINT)
                self._call("POST", f"{API}/networks", scope=target,
                           json={"name": name, "type": "bridge"})
        self._call("POST", f"{API}/networks", scope=scope, timeout=120, json={
            "name": name, "type": "bridge", "description": description,
            "config": {**config, ROLE_KEY: role}})

    def replace_network(self, scope: Scope, name: str, role: str, change: dict,
                        unset: Iterable[str] = ()) -> None:
        """Set and unset keys of the network's config: a PUT, atomic with the read that found the
        role (If-Match)."""
        refuse_caller_keys(change)
        path = f"{API}/networks/{_seg(name)}"
        current = self._call("GET", path, scope=scope)
        check_role("network", name, current.config, role)
        kept = {key: value for key, value in current.config.items() if key not in set(unset)}
        self._call("PUT", path, scope=scope, timeout=120,
                   headers={"If-Match": current.etag} if current.etag else None,
                   json={"config": {**kept, **change},
                         "description": current.data.get("description") or ""})

    def find_network(self, scope: Scope, name: str) -> Resource | None:
        try:
            return self.network(scope, name)
        except NotFound:
            return None

    def find_network_acl(self, scope: Scope, name: str) -> Resource | None:
        try:
            return self._call("GET", f"{API}/network-acls/{_seg(name)}", scope=scope)
        except NotFound:
            return None

    def put_network_acl(self, scope: Scope, name: str, role: str, *, egress: list[dict],
                        ingress: list[dict], description: str) -> None:
        """Create the ACL, or replace all of one that has the role. Always with its whole body:
        a PATCH that has rules and no `config` ends the connection (Incus 7.8, lab,
        2026-12-23)."""
        body = {"description": description, "egress": egress, "ingress": ingress,
                "config": {ROLE_KEY: role}}
        found = self.find_network_acl(scope, name)
        if found is None:
            self._call("POST", f"{API}/network-acls", scope=scope, json={"name": name, **body})
            return
        check_role("network ACL", name, found.config, role)
        self._call("PUT", f"{API}/network-acls/{_seg(name)}", scope=scope, json=body,
                   timeout=120, headers={"If-Match": found.etag} if found.etag else None)

    def port_forward(self, scope: Scope, owner: Owner, name: str, address: str,
                     port: int) -> PortStream:
        """A connection to a port of the instance, made by Incus from inside it. Incus 7.5.1 does
        not check that the address is the instance's own, so it is checked here: `127.0.0.1`, or
        one its state lists. A port that refuses is a 500 with the reason in its text."""
        instance = f"{API}/instances/{_seg(name)}"
        self._owned("instance", name, instance, scope, owner)
        if address != "127.0.0.1" and address not in global_addresses(
                self.instance_state(scope, name)):
            raise ScopeError(f"{address} is not an address of instance {name}")
        path = f"{instance}/port-forward"
        response = self._request("POST", path, scope=scope, stream=True,
                                 json={"address": address, "port": port},
                                 headers={"Upgrade": "tcp", "Connection": "Upgrade"})
        if response.status_code == 101:
            return PortStream(response)
        try:
            response.read()
            self._answer(response, "POST", path)            # raises what Incus said
        finally:
            response.close()
        raise IncusError(response.status_code, "it did not open the port", "POST", path)

    # -- custom volumes ------------------------------------------------------------------

    def _volume_path(self, pool: str, name: str = "") -> str:
        base = f"{API}/storage-pools/{_seg(pool)}/volumes"
        return f"{base}/custom/{_seg(name)}" if name else base

    def get_volume(self, scope: Scope, pool: str, name: str) -> Resource:
        return self._call("GET", self._volume_path(pool, name), scope=scope)

    def find_volume(self, scope: Scope, pool: str, name: str) -> Resource | None:
        try:
            return self.get_volume(scope, pool, name)
        except NotFound:
            return None

    def list_volumes(self, scope: Scope, pool: str) -> list[dict]:
        """Every volume of `pool` in the scope. With an all-projects scope, each one names its
        project and its member (`location`)."""
        return self._call("GET", self._volume_path(pool), scope=scope,
                          params={"recursion": 1}).data

    def volume_state(self, scope: Scope, pool: str, volume_type: str, name: str) -> dict:
        """`usage` of one volume: `total` is its quota (0 when none), and `used` is absent when
        the driver cannot measure it (dir; btrfs without a quota). Image volumes have no state:
        Incus answers 400 "Invalid storage volume type" (measured 2026-10-12).

        Asked through another member, Incus does not follow `?target=` for a custom volume's
        state: it looks for the volume on itself and answers 404 (gb and Rocket, 2026-11-04). So
        a targeted read goes to the target member's own address."""
        path = f"{API}/storage-pools/{_seg(pool)}/volumes/{_seg(volume_type)}/{_seg(name)}/state"
        if scope.target is None:
            return self._call("GET", path, scope=scope).data
        return self._call("GET", path, scope=scope,
                          address=self._member_address(scope.target, "GET", path)).data

    def _member_address(self, member: str, method: str, path: str) -> str:
        address = self._check_member(member).get("url")
        if not address:
            raise IncusError(0, f"cluster member {member!r} has no address", method, path)
        return address

    def create_volume(self, scope: Scope, owner: Owner, pool: str, name: str, *, size: str,
                      config: dict | None = None) -> None:
        config = dict(config or {})
        refuse_caller_keys(config)
        body = {"name": name, "type": "custom",
                "config": {**config, "size": size, **owner.keys()}}
        self._call("POST", self._volume_path(pool), scope=scope, json=body)

    def delete_volume(self, scope: Scope, owner: Owner, pool: str, name: str) -> None:
        path = self._volume_path(pool, name)
        self._owned("volume", name, path, scope, owner)
        self._call("DELETE", path, scope=scope)

    def volume_snapshots(self, scope: Scope, pool: str, name: str) -> list[str]:
        listed = self._call("GET", f"{self._volume_path(pool, name)}/snapshots", scope=scope,
                            params={"recursion": 1}).data or []
        return [s["name"].rpartition("/")[2] for s in listed]

    def snapshot_volume(self, scope: Scope, owner: Owner, pool: str, name: str,
                        snapshot: str) -> Operation:
        path = self._volume_path(pool, name)
        self._owned("volume", name, path, scope, owner)
        return self._call("POST", f"{path}/snapshots", scope=scope, json={"name": snapshot})

    def delete_volume_snapshot(self, scope: Scope, owner: Owner, pool: str, name: str,
                               snapshot: str) -> Operation:
        path = self._volume_path(pool, name)
        self._owned("volume", name, path, scope, owner)
        return self._call("DELETE", f"{path}/snapshots/{_seg(snapshot)}", scope=scope)

    def copy_volume_snapshot(self, scope: Scope, owner: Owner, pool: str, name: str,
                             snapshot: str, copy: str) -> Operation:
        """A new volume from a snapshot, with `owner`'s keys and not the source's. It keeps the
        source's id map: the copy's files are owned as that map left them, and an export of the
        copy then says so in its index (lab, 2026-12-23)."""
        path = self._volume_path(pool, name)
        source = self._owned("volume", name, path, scope, owner=Owner(owner.stack, 0))
        kept = {key: source.config[key] for key in ("size", _IDMAP) if source.config.get(key)}
        body = {"name": copy, "type": "custom", "content_type": "filesystem",
                "config": {**kept, **owner.keys()},
                "source": {"type": "copy", "pool": pool, "name": f"{name}/{snapshot}",
                           "volume_only": True}}
        return self._call("POST", self._volume_path(pool), scope=scope, json=body)

    def export_volume(self, scope: Scope, owner: Owner, pool: str, name: str) -> Iterator[bytes]:
        """The volume as an uncompressed tar, streamed with nothing kept on the member
        (`direct_backup`). Incus answers 200 before it knows how it ends: the reader has to
        check that the archive is whole."""
        path = self._volume_path(pool, name)
        self._owned("volume", name, path, scope, owner)
        response = self._request("POST", f"{path}/backups", scope=scope, stream=True, timeout=3600,
                                 headers={"Accept": "application/octet-stream"},
                                 json={"volume_only": True, "optimized_storage": False,
                                       "compression_algorithm": "none"})
        try:
            if response.is_error or "json" in response.headers.get("content-type", ""):
                response.read()
                _text(response, path)           # raises
                raise IncusError(response.status_code, "it did not stream the volume", "POST", path)
            yield from response.iter_bytes(1 << 20)
        except httpx.HTTPError as error:
            raise IncusUnreachable(f"POST {path}/backups: the stream was cut "
                                   f"({type(error).__name__})") from None
        finally:
            response.close()

    # -- a restore's volumes (ADR 0020, "As built: step 3") -------------------------------
    # Measured on Incus 7.8 (lab/README.md, "Volume import for a restore"). Incus checks a
    # volume's name on one member only, so two members can each hold one of the same name, and
    # an untargeted call on that name then answers 500. Every call here names its member, and a
    # new name is looked for on all of them first.

    def _restore_scope(self, scope: Scope, what: str) -> None:
        if not scope.project or not scope.target:
            raise ScopeError(f"{what} names its project and its member")

    def _holders(self, scope: Scope, pool: str, name: str) -> list[str]:
        """The members that hold a custom volume of this name in the scope's project."""
        everywhere = Scope(project=scope.project, _token=_MINT)
        return sorted(v.get("location") or "" for v in self.list_volumes(everywhere, pool) or []
                      if v.get("type") == "custom" and v.get("name") == name)

    def _refuse_taken(self, scope: Scope, pool: str, name: str) -> None:
        holders = self._holders(scope, pool, name)
        if holders:
            raise OwnershipError(f"a volume named {name} already exists in pool {pool} "
                                 f"(on {', '.join(holders)}); nothing is put in its place")

    def import_volume(self, scope: Scope, owner: Owner, pool: str, name: str,
                      archive: Callable[[dict], Iterable[bytes]]) -> Operation:
        """A new volume from the archive of an export, sent as it is produced. `archive` is
        called with the keys the volume must have: Incus takes a volume's whole config from the
        archive's index, and reads `X-Incus-config` for nothing.

        The volume is born a restore's incoming one, or part of a temporary copy, never a
        stack's own: it is listed before it is complete, and a failed import shows it until the
        end. The request goes to the
        member's own address (five times faster than through another member). Incus answers
        only once it has the whole body, and it cannot tell an archive cut between two files
        from a whole one: `archive` must raise unless it reached the end, which closes the
        connection and leaves nothing."""
        self._restore_scope(scope, "an import")
        if not (owner.restore or owner.copy_of):
            raise OwnershipError(f"volume {name}: an imported volume belongs to a restore, "
                                 f"until that restore puts it in place, or to a temporary copy")
        self._refuse_taken(scope, pool, name)
        path = f"{self._volume_path(pool)}/custom"
        address = self._member_address(scope.target, "POST", path)
        body = archive(owner.keys())
        try:
            # No X-Incus-type: `iso` makes a volume whose content is the archive itself.
            response = self._request(
                "POST", path, scope=scope, content=body, timeout=3600, address=address,
                headers={"Content-Type": "application/octet-stream", "X-Incus-name": name})
        finally:
            close = getattr(body, "close", None)
            if close is not None:
                close()
        operation = self._answer(response, "POST", path)
        if not isinstance(operation, Operation):
            raise IncusError(response.status_code, "the import answered no operation", "POST", path)
        return operation

    def find_volume_import(self, scope: Scope, pool: str, name: str) -> Operation | None:
        """The import that is making this volume now, or None. Incus names the volume in the
        operation's resources and the member in its `location`, lists it on every member, and
        does not let it be cancelled. One that has ended is not returned, whatever its end."""
        self._restore_scope(scope, "an import")
        resource = self._volume_path(pool, name)
        for found, touched in self._running(scope):
            if found.description == _IMPORT and resource in touched \
                    and found.location == scope.target:
                return found
        return None

    def _running(self, scope: Scope) -> Iterator[tuple[Operation, set[str]]]:
        """The operations of the scope's project that run on any member, each with the paths of
        the objects it names."""
        everywhere = Scope(project=scope.project, _token=_MINT)
        listed = self._call("GET", f"{API}/operations", scope=everywhere,
                            params={"recursion": 1}).data or {}
        for found in listed.get("running") or []:
            if found.get("id"):
                operation = _operation(found)
                yield operation, {path.partition("?")[0] for paths in operation.resources.values()
                                  for path in paths or []}

    def running_on(self, scope: Scope, instances: Iterable[str],
                   volumes: Iterable[tuple[str, str]]) -> list[Operation]:
        """The operations that run now on any of these instances, or of these custom volumes
        (pool, name), whoever asked for them."""
        wanted = {f"{API}/instances/{_seg(name)}" for name in instances} \
            | {self._volume_path(pool, name) for pool, name in volumes}
        return [found for found, touched in self._running(scope) if wanted & touched]

    def rename_volume(self, scope: Scope, owner: Owner, pool: str, name: str,
                      new_name: str) -> Resource:
        """Incus answers at once, and refuses while a running instance has the volume. A stopped
        instance's device follows the new name. 30 s is too short a wait: Incus 7.5.1 took
        30.2 s for one (PLAN 0.10)."""
        self._restore_scope(scope, "a rename")
        path = self._volume_path(pool, name)
        self._owned("volume", name, path, scope, owner, exact=True)
        self._refuse_taken(scope, pool, new_name)
        return self._call("POST", path, scope=scope, json={"name": new_name}, timeout=120)

    def retag_volume(self, scope: Scope, owner: Owner, pool: str, name: str, to: Owner) -> None:
        """Replace the volume's `user.corral.*` keys with `to`'s, inside its stack, atomically
        with the read that checked them (If-Match). The rest of its config goes back as read."""
        self._restore_scope(scope, "a retag")
        if to.stack != owner.stack:
            raise OwnershipError(f"volume {name} stays in stack {owner.stack}")
        path = self._volume_path(pool, name)
        current = self._owned("volume", name, path, scope, owner, exact=True)
        if not current.etag:
            raise IncusError(0, "the volume came without an ETag, so the write would not be "
                                "atomic with the read", "PUT", path)
        kept = {key: value for key, value in current.config.items() if not key.startswith(PREFIX)}
        body = {"config": {**kept, **to.keys()},
                "description": current.data.get("description") or ""}
        self._call("PUT", path, scope=scope, json=body, headers={"If-Match": current.etag})
        # Read back: a PUT that Incus accepted and did not apply would pass for a retag.
        self._owned("volume", name, path, scope, to, exact=True)

    # -- images --------------------------------------------------------------------------
    # The image cache: what instances were created from, kept until `images.remote_cache_expiry`
    # after its last use. No image carries corral's keys: an instance is a copy, so deleting an
    # image touches no instance, and the next create downloads it again.

    def images(self, scope: Scope) -> list[dict]:
        return self._call("GET", f"{API}/images", scope=scope, params={"recursion": 1}).data or []

    def pull_image(self, scope: Scope, source: dict, image_type: str) -> Operation:
        """Download `source` (an instance's image source) into the scope's project ahead of a
        create. It is not `cached`, so `images.remote_cache_expiry` never removes it."""
        body = {"source": {**source, "mode": "pull", "image_type": image_type},
                "auto_update": True}
        return self._call("POST", f"{API}/images", scope=scope, json=body)

    def delete_image(self, scope: Scope, fingerprint: str) -> Operation:
        return self._call("DELETE", f"{API}/images/{_seg(fingerprint)}", scope=scope)

    # -- operations ----------------------------------------------------------------------

    def find_operation(self, path: str) -> Operation | None:
        """An operation somebody recorded, or None once Incus has forgotten it."""
        try:
            return _operation(self._call("GET", path).data)
        except NotFound:
            return None

    def wait(self, operation: Operation, timeout: float) -> OperationResult:
        """Wait up to `timeout` seconds. Never raises for a vanished operation (404)."""
        try:
            resource = self._call("GET", f"{operation.path}/wait",
                                  params={"timeout": int(timeout)}, timeout=timeout + 10)
        except NotFound:
            return OperationResult(operation, Outcome.VANISHED)
        meta = resource.data or {}
        return OperationResult(operation, outcome_of(meta.get("status", "")),
                               error=meta.get("err", ""), metadata=meta.get("metadata") or {})
