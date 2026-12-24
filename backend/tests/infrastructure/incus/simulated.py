"""
An Incus with state, for the stack domain's tests: instances, custom volumes, pools, a bridge,
files, exec and operations, answering in the shapes the lab recorded (fixtures/ and
lab/README.md). The client's own behaviour is tested against the recorded fixtures (fake.py) and
the lab (test_lab.py); this is for plans and operations that need many calls to agree.

Knobs: `fail_create` (instance name → error), `fail_update` (instance name → error: its PUT's
operation fails and changes nothing), `hold` (operation descriptions that stay Running, so a
wait times out), `end_on_wait` (descriptions whose running operation ends well when it is next
waited for), `vanish` (descriptions whose operation is gone when waited on),
`exec_returns` (instance name → list of exit codes, the last one repeating), and `exec_rules`
(a function of instance and command returning (exit code, stderr), or those and stdout, or None to
fall through). `logs` holds what the execs printed, until it is deleted.

For a restore (lab/README.md, "Volume import for a restore"): `fail_import` (the import's
operation fails with that error and leaves nothing; as a dict, volume name → error, only the
imports of those names fail), `half_import` (the volume is left with half
its data and the operation is gone, as after `incusd` died while unpacking), `rename_follows`
(False: a stopped instance's device keeps the old name), `lose_answer` (label → n: the nth
`rename`, `retag` or `delete` is done and its answer lost), `after_volume_read` (called once,
after the next read of a volume: something that changes it behind the reader's back),
`no_volume_etag` (a volume is read without its ETag) and `ignore_volume_put` (a volume's PUT is
answered and not applied). Operations are listed by state, as `GET /1.0/operations?recursion=1`
does.

`server_config` (member → that member's own server keys, `storage.backups_volume` among them)
and `volume_used` (volume name → what its state gives as `used`; None: no such key) are for the
directory Incus spools an import in.

For the temporary copy a backup is verified in (lab/README.md, "Isolation of a stack's copy"):
`isolated` (False: the isolated network keeps nothing in, and Incus still shows it as it was
written), `canary` (a function that changes the answers the canary's script gets, a dict of
question → (exit code, text)), `ports` (a function of instance, address and port, returning the
bytes the port answers, None for one that refuses, or an exception to raise), `nic_names`
(instance → what its guest calls `eth0`), `ignore_network_key` (a key of a network's or an ACL's
PUT that is answered and not applied), `next_subnet` (what `auto` becomes), `network_of`
((network, member) → the keys that member alone has), `extensions` and `memory`. An ephemeral
instance is deleted by its stop, and one an evacuation stopped starts again when its member is
restored, as Incus 7.5 and 7.8 do.
"""

import io
import itertools
import json
import re
import tarfile
import uuid

import httpx
import yaml

from infrastructure.incus.extensions import REQUIRED

GiB = 2**30
INDEX = "backup/index.yaml"
IMPORTING = "Restoring custom volume backup"


def index_yaml(name: str, pool: str, driver: str, location: str, config: dict) -> bytes:
    """`backup/index.yaml` of a volume exported without its snapshots, as Incus 7.8 writes it
    (tests/domains/backups/fixtures/index.yaml is one recorded in the lab)."""
    lines = [f"name: {name}", f"backend: {driver}", f"pool: {pool}", "optimized: false",
             "optimized_header: false", "type: custom", "config:", "  volume:",
             "    config:" if config else "    config: {}"]
    lines += [f"      {key}: {yaml.safe_dump(value, width=10**6).splitlines()[0]}"
              for key, value in sorted(config.items())]
    lines += ['    description: ""', f"    name: {name}", "    type: custom", "    used_by: []",
              f"    location: {location}", "    content_type: filesystem", "    project: default",
              "    created_at: 2026-12-23T06:16:47.138610354Z"]
    return "\n".join(lines).encode() + b"\n"


# A trimmed `/1.0/metadata/configuration`, in the shape Incus 7.5.1 answered on gb (2026-10-13).
CONFIG_METADATA = {"configs": {"instance": {
    "boot": {"keys": [{"boot.autorestart": {
        "liveupdate": "no", "shortdesc": "Whether to automatically restart an instance on "
        "unexpected exit", "type": "bool"}}]},
    "resource-limits": {"keys": [{"limits.cpu": {
        "defaultdesc": "1 (VMs)", "liveupdate": "yes",
        "shortdesc": "Which CPUs to expose to the instance", "type": "string"}}]},
    "volatile": {"keys": [{"volatile.<name>.apply_quota": {"shortdesc": "Disk quota",
                                                            "type": "string"}}]},
}}}


def _sync(metadata, etag=None, status=200):
    headers = {"ETag": etag} if etag else {}
    return httpx.Response(status, json={"type": "sync", "status": "Success", "status_code": 200,
                                        "metadata": metadata}, headers=headers)


def _pseudo_file(content: bytes) -> httpx.Response:
    """A sysfs file as Incus serves it (gb, 2026-10-29): its stat size, 4096, as Content-Length,
    then the real bytes, then the connection closed."""
    def body():
        yield content
        raise httpx.RemoteProtocolError(
            f"peer closed connection without sending complete message body: received "
            f"{len(content)} bytes, expected 4096")
    return httpx.Response(200, content=body(), headers={
        "X-Incus-type": "file", "X-Incus-mode": "0444", "Content-Length": "4096"})


class _Port:
    """The stream of a port-forward: the answer comes once something was sent."""

    def __init__(self, answer: bytes | Exception):
        self._answer, self.sent, self.closed = answer, b"", False

    def write(self, data, timeout=None):
        self.sent += data

    def read(self, limit, timeout=None):
        if isinstance(self._answer, Exception):
            raise self._answer
        piece, self._answer = self._answer[:limit], self._answer[limit:]
        return piece

    def close(self):
        self.closed = True


def _error(code, message):
    return httpx.Response(code, json={"type": "error", "error_code": code, "error": message})


class SimulatedIncus:
    def __init__(self, member="node01", address="192.0.2.10", groups=("default",)):
        self.member = member
        self.address = address
        self.members = [{"server_name": member, "url": f"https://{address}:8443",
                         "roles": ["database-leader", "database"], "status": "Online",
                         "message": "Fully operational", "groups": list(groups),
                         "architecture": "x86_64", "description": "", "config": {},
                         "failure_domain": "default"}]
        self.cluster_groups = ["default", "ssd"]
        self.member_etag = 1
        self.member_puts: list[dict] = []
        self.projects = {"default"}
        self.pools = {
            "corral": {"driver": "btrfs", "config": {"size": "200GiB",
                                                     "source": "/var/lib/incus/disks/corral.img"},
                       "space": {"total": 200 * GiB, "used": 1 * GiB}},
        }
        self.networks = {"incusbr0": {"name": "incusbr0", "type": "bridge", "managed": True,
                                      "config": {"ipv4.address": "10.42.0.1/24"}}}
        self.instances: dict[tuple, dict] = {}
        self.volumes: dict[tuple, dict] = {}
        self.operations: dict[str, dict] = {}
        self.files: dict[tuple, dict] = {}
        self.execs: list[tuple] = []
        self.exec_returns: dict[str, list[int]] = {}
        self.exec_rules = None
        self.logs: dict[str, str] = {}
        self.static_leases: list[str] = []
        self.snapshots: dict[tuple, list[dict]] = {}
        self.images: list[dict] = []
        self.certificates: list[dict] = []
        self.images_error: str | None = None
        self.warnings: list[dict] = []
        self.warnings_error: str | None = None
        self.metrics_calls = 0
        self.state_calls = 0
        self.metrics_cache = 1      # /1.0/metrics changes every Nth call (Incus caches ~8 s)
        self.metrics_error: str | None = None
        self.gpus: list[dict] = []           # /1.0/resources' gpu.cards
        self.resources_error: str | None = None
        self.host_rx = 10_000
        self.restored: list[tuple] = []
        self.rebuilt: list[tuple] = []
        self.backups: dict[tuple, list[dict]] = {}
        self.cut_export = False
        self.fail_import: str | dict[str, str] | None = None
        self.half_import = False
        self.rename_follows = True
        self.lose_answer: dict[str, int] = {}
        self.after_volume_read = None
        self.no_volume_etag = False
        self.ignore_volume_put = False
        self.server_config: dict[str, dict] = {}
        self.volume_used: dict[str, int | None] = {}
        self.fail_create: dict[str, str] = {}
        self.fail_update: dict[str, str] = {}
        self.end_on_wait: set[str] = set()
        self.fail_on_wait: dict[str, str] = {}
        self.ignore_update: set[str] = set()
        self.hold: set[str] = set()
        self.vanish: set[str] = set()
        self.acls: dict[str, dict] = {}
        self.isolated = True
        self.canary = None
        self.next_subnet = "10.168.126.1/24"
        self.network_of: dict[tuple, dict] = {}
        self.evacuated: list[tuple] = []
        self.ports = None
        self.forwards: list[tuple] = []
        self.nic_names: dict[str, str] = {}
        self.ignore_network_key: str | None = None
        self.extensions = sorted(REQUIRED)
        self.memory = {"total": 16 * GiB, "used": 3 * GiB}
        # As the lab answers: every feature of the default project is its own.
        self.project_config: dict[str, dict] = {"default": {
            "features.images": "true", "features.networks": "true", "features.profiles": "true",
            "features.storage.volumes": "true"}}
        self.requests: list[httpx.Request] = []
        self._addresses = itertools.count(10)

    # -- helpers --------------------------------------------------------------------------

    def add_unmanaged(self, name, project="default", status="Running"):
        self.instances[(project, name)] = self._instance(name, project, {}, {}, "container",
                                                         status)

    def _instance(self, name, project, config, devices, type_, status="Stopped"):
        pinned = ((devices or {}).get("eth0") or {}).get("ipv4.address")
        return {"name": name, "project": project, "location": self.member, "type": type_,
                "status": status, "config": dict(config), "devices": dict(devices or {}),
                "address": pinned or f"10.42.0.{next(self._addresses)}"}

    def _operation(self, description, resources=None, metadata=None, err="", ok=True,
                   location=None, project="default"):
        op_id = str(uuid.uuid4())
        status = "Running" if description in self.hold else ("Success" if ok else "Failure")
        self.operations[op_id] = {"id": op_id, "class": "task", "description": description,
                                  "status": status, "err": err, "metadata": metadata or {},
                                  "resources": resources or {}, "may_cancel": False,
                                  "location": location or self.member, "project": project}
        return httpx.Response(202, json={
            "type": "async", "status": "Operation created", "status_code": 100,
            "operation": f"/1.0/operations/{op_id}",
            "metadata": {**self.operations[op_id], "status": "Running"}})

    def _stop(self, key):
        """A stopped instance ends its commands, and is no more if it was ephemeral."""
        for operation in self.operations.values():
            if operation["description"] == "Executing command" \
                    and operation["status"] == "Running" \
                    and f"/1.0/instances/{key[1]}" in operation["resources"]["instances"]:
                operation["status"] = "Failure"
        if self.instances[key].get("ephemeral"):
            del self.instances[key]
        else:
            self.instances[key]["status"] = "Stopped"

    def _project(self, request):
        return request.url.params.get("project", "default")

    def _answering(self, request):
        """The member whose address the request was sent to."""
        for member in self.members:
            if httpx.URL(member["url"]).host == request.url.host:
                return member["server_name"]
        return self.member

    def sent(self, method):
        return [r for r in self.requests if r.method == method]

    def _lost(self, label):
        """Whether this is the request whose answer never arrives. What it asked for is done."""
        left = self.lose_answer.get(label)
        if left is None:
            return False
        if left > 1:
            self.lose_answer[label] = left - 1
            return False
        del self.lose_answer[label]
        return True

    def _mounting(self, project, pool, name, status=None):
        """(instance, device name) for each disk device on this custom volume."""
        return [(instance, device_name)
                for (iproject, _), instance in self.instances.items() if iproject == project
                for device_name, device in instance["devices"].items()
                if device.get("type") == "disk" and device.get("pool") == pool
                and device.get("source") == name
                and (status is None or instance["status"] == status)]

    def instance(self, name, project="default"):
        return self.instances.get((project, name))

    # -- routing --------------------------------------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        for pattern, verb, handler in self._routes():
            match = re.fullmatch(pattern, path)
            if match and verb == method:
                return handler(request, *match.groups())
        return _error(404, f"not simulated: {method} {path}")

    def _routes(self):
        return [
            (r"/1\.0", "GET", self._server),
            (r"/1\.0/cluster/members", "GET", lambda r: _sync(self.members)),
            (r"/1\.0/metrics", "GET", self._metrics),
            (r"/1\.0/resources", "GET", self._resources),
            (r"/1\.0/networks", "GET", self._list_networks),
            (r"/1\.0/networks", "POST", self._create_network),
            (r"/1\.0/networks/([^/]+)", "PUT", self._put_network),
            (r"/1\.0/network-acls", "POST", self._create_acl),
            (r"/1\.0/network-acls/([^/]+)", "GET", self._get_acl),
            (r"/1\.0/network-acls/([^/]+)", "PUT", self._put_acl),
            (r"/1\.0/projects", "GET", lambda r: _sync(
                [{"name": p, "config": self.project_config.get(p, {})}
                 for p in sorted(self.projects)])),
            (r"/1\.0/instances/([^/]+)/port-forward", "POST", self._port_forward),
            (r"/1\.0/networks/([^/]+)/state", "GET", self._network_state),
            (r"/1\.0/cluster/members/([^/]+)", "GET", self._member),
            (r"/1\.0/cluster/members/([^/]+)", "PUT", self._put_member),
            (r"/1\.0/cluster/members/([^/]+)/state", "POST", self._member_state),
            (r"/1\.0/cluster/groups", "GET", lambda r: _sync(
                [f"/1.0/cluster/groups/{g}" for g in self.cluster_groups])),
            (r"/1\.0/projects/([^/]+)", "GET", self._get_project),
            (r"/1\.0/networks/([^/]+)", "GET", self._network),
            (r"/1\.0/networks/([^/]+)/leases", "GET", self._leases),
            (r"/1\.0/instances/([^/]+)/files", "GET", self._read_file),
            (r"/1\.0/instances/([^/]+)/files", "DELETE", self._delete_file),
            (r"/1\.0/instances/([^/]+)/logs/exec-output/([^/]+)", "GET", self._exec_log),
            (r"/1\.0/instances/([^/]+)/logs/exec-output/([^/]+)", "DELETE",
             self._delete_exec_log),
            (r"/1\.0/instances/([^/]+)/console", "GET", self._console),
            (r"/1\.0/instances/([^/]+)/logs", "GET", self._list_logs),
            (r"/1\.0/instances/([^/]+)/logs/([^/]+)", "GET", self._instance_log),
            (r"/1\.0/metadata/configuration", "GET", lambda r: _sync(CONFIG_METADATA)),
            (r"/1\.0/images", "GET", self._list_images),
            (r"/1\.0/images", "POST", self._pull_image),
            (r"/1\.0/certificates", "GET", lambda r: _sync(self.certificates)),
            (r"/1\.0/images/([^/]+)", "DELETE", self._delete_image),
            (r"/1\.0/warnings", "GET", lambda r: _error(500, self.warnings_error)
             if self.warnings_error else _sync(self.warnings)),
            (r"/1\.0/warnings/([^/]+)", "PATCH", self._patch_warning),
            (r"/1\.0/instances/([^/]+)/snapshots", "GET", self._list_snapshots),
            (r"/1\.0/instances/([^/]+)/snapshots", "POST", self._create_snapshot),
            (r"/1\.0/instances/([^/]+)/snapshots/([^/]+)", "DELETE", self._delete_snapshot),
            (r"/1\.0/instances/([^/]+)", "PUT", self._put_instance),
            (r"/1\.0/instances/([^/]+)", "POST", self._post_instance),
            (r"/1\.0/instances/([^/]+)/rebuild", "POST", self._rebuild),
            (r"/1\.0/instances/([^/]+)/console", "POST", self._console_vga),
            (r"/1\.0/instances/([^/]+)/backups", "GET", self._list_backups),
            (r"/1\.0/instances/([^/]+)/backups", "POST", self._create_backup),
            (r"/1\.0/instances/([^/]+)/backups/([^/]+)", "DELETE", self._delete_backup),
            (r"/1\.0/instances/([^/]+)/backups/([^/]+)/export", "GET", self._export_backup),
            (r"/1\.0/storage-pools", "GET", self._list_pools),
            (r"/1\.0/storage-pools/([^/]+)", "GET", self._get_pool),
            (r"/1\.0/storage-pools/([^/]+)/resources", "GET", self._pool_resources),
            (r"/1\.0/storage-pools/([^/]+)/volumes", "GET", self._list_volumes),
            (r"/1\.0/storage-pools/([^/]+)/volumes", "POST", self._create_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom", "POST", self._import_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)", "GET", self._get_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)", "POST", self._rename_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)", "PUT", self._put_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)/snapshots", "GET",
             self._list_volume_snapshots),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)/snapshots", "POST",
             self._create_volume_snapshot),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)/snapshots/([^/]+)", "DELETE",
             self._delete_volume_snapshot),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)/backups", "POST",
             self._export_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/custom/([^/]+)", "DELETE",
             self._delete_volume),
            (r"/1\.0/storage-pools/([^/]+)/volumes/([^/]+)/([^/]+)/state", "GET",
             self._volume_state),
            (r"/1\.0/instances", "GET", self._list_instances),
            (r"/1\.0/instances", "POST", self._create_instance),
            (r"/1\.0/instances/([^/]+)", "GET", self._get_instance),
            (r"/1\.0/instances/([^/]+)", "DELETE", self._delete_instance),
            (r"/1\.0/instances/([^/]+)/state", "GET", self._instance_state),
            (r"/1\.0/instances/([^/]+)/state", "PUT", self._change_state),
            (r"/1\.0/instances/([^/]+)/files", "POST", self._push_file),
            (r"/1\.0/instances/([^/]+)/exec", "POST", self._exec),
            (r"/1\.0/operations", "GET", self._list_operations),
            (r"/1\.0/operations/([^/]+)", "GET", self._get_operation),
            (r"/1\.0/operations/([^/]+)/wait", "GET", self._wait),
        ]

    # -- cluster --------------------------------------------------------------------------

    def _server(self, request):
        """`config` holds the keys of the member asked: some of them are member-specific."""
        member = request.url.params.get("target", self._answering(request))
        return _sync({"auth": "trusted", "environment": {"server_clustered": True},
                      "api_extensions": self.extensions,
                      "config": dict(self.server_config.get(member) or {})})

    def _member(self, request, name):
        for member in self.members:
            if member["server_name"] == name:
                return _sync(member, etag=f'"m{self.member_etag}"')
        return _error(404, "Cluster member not found")

    def _put_member(self, request, name):
        member = next((m for m in self.members if m["server_name"] == name), None)
        if member is None:
            return _error(404, "Cluster member not found")
        if request.headers.get("If-Match") not in (None, f'"m{self.member_etag}"'):
            return _error(412, "ETag doesn't match")
        body = json.loads(request.content)
        unknown = set(body["groups"]) - set(self.cluster_groups)
        if unknown:
            return _error(404, f"Cluster group not found: {sorted(unknown)[0]}")
        self.member_puts.append(body)
        member.update({k: body[k] for k in ("description", "roles", "failure_domain", "groups",
                                            "config")})
        self.member_etag += 1
        return _sync({})

    def _member_state(self, request, name):
        member = next((m for m in self.members if m["server_name"] == name), None)
        if member is None:
            return _error(404, "Cluster member not found")
        body = json.loads(request.content)
        description = {"evacuate": "Evacuating cluster member",
                       "restore": "Restoring cluster member"}[body["action"]]
        if description not in self.hold:
            member["status"] = "Evacuated" if body["action"] == "evacuate" else "Online"
            running = [key for key, i in self.instances.items()
                       if i["location"] == name and i["status"] == "Running"
                       and i["config"].get("cluster.evacuate") == "stop"]
            if body["action"] == "evacuate":
                self.evacuated = running
                for key in running:
                    self._stop(key)
            for key in self.evacuated if body["action"] == "restore" else []:
                if key in self.instances:
                    self.instances[key]["status"] = "Running"
        return self._operation(description, metadata={"mode": body.get("mode")})

    def _get_project(self, request, name):
        if name in self.projects:
            return _sync({"name": name})
        return _error(404, "Project not found")

    def _network(self, request, name):
        if name not in self.networks:
            return _error(404, "Network not found")
        network = self.networks[name]
        users = [f"/1.0/instances/{instance}"
                 + ("" if project == "default" else f"?project={project}")
                 for (project, instance), held in self.instances.items()
                 if any(device.get("network") == name for device in held["devices"].values())]
        its_own = self.network_of.get((name, request.url.params.get("target")), {})
        return _sync({"status": "Created", "used_by": users,
                      "locations": [m["server_name"] for m in self.members], **network,
                      "config": {**network["config"], **its_own}},
                     etag=f'"n{network.get("version", 1)}"')

    def _create_network(self, request):
        """One pending definition for each member, then the network. `auto` becomes a subnet, the
        same one for every member (lab, 2026-12-23)."""
        body, member = json.loads(request.content), request.url.params.get("target")
        name, known = body["name"], self.networks.get(body["name"])
        if member is not None:
            if known and (known["status"] != "Pending" or member in known["locations"]):
                return _error(400, f'The network is already defined on member "{member}"')
            self.networks.setdefault(name, {
                "name": name, "type": body["type"], "managed": True, "config": {},
                "status": "Pending", "locations": []})["locations"].append(member)
            return _sync({}, status=201)
        if known is None or set(known["locations"]) != {m["server_name"] for m in self.members}:
            return _error(400, "Network not defined on nodes")
        if known["status"] != "Pending":
            return _error(400, "The network is already created")
        config = dict(body["config"])
        if config.get("ipv4.address") == "auto":
            config["ipv4.address"] = self.next_subnet
        known.update(config=config, status="Created", description=body["description"])
        return _sync({}, status=201)

    def _changed(self, held, body, etag):
        """What a PUT leaves, or the refusal. `ignore_network_key` keeps its old value."""
        if etag not in (None, f'"n{held.get("version", 1)}"'):
            return _error(412, "ETag doesn't match")
        for part, value in body.items():
            if part == self.ignore_network_key:
                continue
            if part == "config" and self.ignore_network_key in {**value, **held["config"]}:
                key = self.ignore_network_key
                value = {k: v for k, v in value.items() if k != key} | (
                    {key: held["config"][key]} if key in held["config"] else {})
            held[part] = value
        held["version"] = held.get("version", 1) + 1
        return _sync({})

    def _put_network(self, request, name):
        body = json.loads(request.content)
        acl = body["config"].get("security.acls")
        if acl and acl not in self.acls:
            return _error(400, f"Network ACL {acl!r} does not exist")
        return self._changed(self.networks[name], body, request.headers.get("If-Match"))

    def _create_acl(self, request):
        body = json.loads(request.content)
        if body["name"] in self.acls:
            return _error(409, "The network ACL already exists")
        self.acls[body["name"]] = dict(body)
        return _sync({}, status=201)

    def _get_acl(self, request, name):
        if name not in self.acls:
            return _error(404, "Network ACL not found")
        return _sync(self.acls[name], etag=f'"n{self.acls[name].get("version", 1)}"')

    def _put_acl(self, request, name):
        """A body without `config` closes the connection, as Incus 7.8 does (lab, 2026-12-23)."""
        body = json.loads(request.content)
        if "config" not in body:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return self._changed(self.acls[name], body, request.headers.get("If-Match"))

    def _metrics(self, request):
        """Counters that grow on every call: half a CPU-second and 1000 bytes in each."""
        if self.metrics_error:
            return _error(500, self.metrics_error)
        self.metrics_calls += 1
        step = (self.metrics_calls - 1) // self.metrics_cache + 1
        lines = ['# TYPE incus_storage_pool_size_bytes gauge',
                 'incus_storage_pool_size_bytes{driver="btrfs",pool="corral"} 214748364800',
                 'incus_storage_pool_used_bytes{driver="btrfs",pool="corral"} 1073741824']
        for (project, name), instance in self.instances.items():
            if instance["status"] != "Running":
                continue
            labels = f'name="{name}",project="{project}",type="container"'
            lines += [
                f'incus_cpu_seconds_total{{cpu="0",mode="user",{labels}}} {0.25 * step}',
                f'incus_cpu_seconds_total{{cpu="0",mode="system",{labels}}} {0.25 * step}',
                f'incus_cpu_effective_total{{{labels}}} 2',
                f'incus_memory_MemTotal_bytes{{{labels}}} {256 * 2**20}',
                f'incus_memory_MemAvailable_bytes{{{labels}}} {200 * 2**20}',
                f'incus_network_receive_bytes_total{{device="eth0",{labels}}} {1000 * step}',
                f'incus_network_receive_bytes_total{{device="lo",{labels}}} 999999',
                f'incus_network_transmit_bytes_total{{device="eth0",{labels}}} {500 * step}',
                f'incus_procs_total{{{labels}}} 7',
                f'incus_disk_read_bytes_total{{device="sda",{labels}}} {8000 * step}',
            ]
        return httpx.Response(200, text="\n".join(lines) + "\n")

    def _list_networks(self, request):
        return _sync([{**network, "name": name} for name, network in self.networks.items()] +
                     [{"name": "enp5s0", "type": "physical", "managed": False},
                      {"name": "lo", "type": "loopback", "managed": False}])

    def _network_state(self, request, name):
        if name == "enp5s0":
            self.host_rx += 2000
            return _sync({"state": "up", "counters": {"bytes_received": self.host_rx,
                                                      "bytes_sent": self.host_rx // 2}})
        return _sync({"state": "up", "counters": {"bytes_received": 0, "bytes_sent": 0}})

    def _leases(self, request, name):
        leases = [{"hostname": f"{name}.gw", "address": "10.42.0.1", "type": "gateway"}]
        leases += [{"hostname": f"static-{i}", "address": a, "type": "static"}
                   for i, a in enumerate(self.static_leases)]
        for (_, instance_name), instance in self.instances.items():
            pinned = (instance["devices"].get("eth0") or {}).get("ipv4.address")
            leases.append({"hostname": instance_name, "address": instance["address"],
                           "type": "static" if pinned else "dynamic"})
        return _sync(leases)

    # -- pools and volumes ----------------------------------------------------------------

    def _pool_entry(self, name, with_member_config):
        pool = self.pools[name]
        config = dict(pool["config"]) if with_member_config else {}
        return {"name": name, "driver": pool["driver"], "config": config,
                "locations": [m["server_name"] for m in self.members], "status": "Created"}

    def _list_pools(self, request):
        return _sync([self._pool_entry(n, False) for n in self.pools])

    def _get_pool(self, request, name):
        if name not in self.pools:
            return _error(404, "Storage pool not found")
        return _sync(self._pool_entry(name, "target" in request.url.params), etag="p1")

    def _resources(self, request):
        if self.resources_error:
            return httpx.Response(500, json={"type": "error", "error": self.resources_error,
                                             "error_code": 500})
        return _sync({"memory": self.memory, "cpu": {"total": 8},
                      "gpu": {"cards": self.gpus, "total": len(self.gpus)}})

    def _pool_resources(self, request, name):
        used = self.pools[name]["space"]["used"]
        return _sync({"space": {"total": self.pools[name]["space"]["total"], "used": used}})

    def _list_volumes(self, request, pool):
        """With `target`, only that member's volumes (lab, 2026-12-23)."""
        all_projects = request.url.params.get("all-projects") == "true"
        project, member = self._project(request), request.url.params.get("target")
        listed = []
        for (vproject, vpool, name), volume in self.volumes.items():
            if vpool == pool and (all_projects or vproject == project):
                listed.append({"name": name, "type": "custom", "project": vproject,
                               "location": volume.get("location", self.member),
                               "config": dict(volume["config"]),
                               "used_by": []})
        for (iproject, name), instance in self.instances.items():
            root = instance["devices"].get("root") or {}
            if root.get("pool") == pool and (all_projects or iproject == project):
                listed.append({"name": name, "type": "container", "project": iproject,
                               "location": self.member, "config": {}, "used_by": []})
        return _sync([v for v in listed if member is None or v["location"] == member])

    def _create_volume(self, request, pool):
        body = json.loads(request.content)
        key = (self._project(request), pool, body["name"])
        if key in self.volumes:
            return _error(409, "Volume by that name already exists")
        source = body.get("source") or {}
        if source.get("type") == "copy":
            name, _, snapshot = source["name"].partition("/")
            original = self.volumes.get((key[0], source["pool"], name))
            if original is None or snapshot not in original.get("snapshots", {}):
                return _error(404, "Storage volume snapshot not found")
            self.volumes[key] = {"config": dict(body.get("config") or {}),
                                 "location": original.get("location", self.member),
                                 "data": original["snapshots"][snapshot]}
            return self._operation("Copying storage volume")
        self.volumes[key] = {"config": dict(body.get("config") or {}),
                             "location": request.url.params.get("target", self.member)}
        return _sync({})

    def _get_volume(self, request, pool, name):
        volume = self.volumes.get((self._project(request), pool, name))
        if volume is None:
            return _error(404, "Storage volume not found")
        answer = _sync({"name": name, "type": "custom", "config": dict(volume["config"]),
                        "description": volume.get("description", ""),
                        "location": volume.get("location", self.member)},
                       etag=None if self.no_volume_etag else self._volume_etag(volume))
        if self.after_volume_read is not None:
            change, self.after_volume_read = self.after_volume_read, None
            change()
        return answer

    @staticmethod
    def _volume_etag(volume):
        return f'"v{volume.get("version", 1)}"'

    def _put_volume(self, request, pool, name):
        """The whole config, replaced. Honoured only with the ETag of the latest read."""
        volume = self.volumes.get((self._project(request), pool, name))
        if volume is None:
            return _error(404, "Storage volume not found")
        given = request.headers.get("If-Match")
        if given is not None and given != self._volume_etag(volume):
            return _error(412, f"ETag doesn't match: {self._volume_etag(volume)} vs {given}")
        body = json.loads(request.content)
        if self.ignore_volume_put:
            return _sync({})
        volume["config"] = dict(body.get("config") or {})
        volume["description"] = body.get("description", "")
        volume["version"] = volume.get("version", 1) + 1
        if self._lost("retag"):
            raise httpx.ReadError("the answer was lost")
        return _sync({})

    def _rename_volume(self, request, pool, name):
        """Synchronous. Refused while a running instance has the volume; a stopped instance's
        device follows the new name (Incus 7.8, lab, 2026-12-23)."""
        project = self._project(request)
        volume = self.volumes.get((project, pool, name))
        if volume is None:
            return _error(404, "Storage volume not found on this cluster member")
        new_name = json.loads(request.content)["name"]
        if (project, pool, new_name) in self.volumes:
            return _error(409, "Volume by that name already exists")
        if self._mounting(project, pool, name, "Running"):
            return _error(500, "Volume is still in use by running instances")
        if self.rename_follows:
            for instance, device in self._mounting(project, pool, name):
                instance["devices"][device] = {**instance["devices"][device], "source": new_name}
        del self.volumes[(project, pool, name)]
        volume["version"] = volume.get("version", 1) + 1
        self.volumes[(project, pool, new_name)] = volume
        if self._lost("rename"):
            raise httpx.ReadError("the answer was lost")
        return _sync({})

    def _import_volume(self, request, pool):
        """The body is the archive of an export. Incus answers once it has all of it, takes the
        new volume's config from the index and nothing from the headers but its name, lists
        the volume from the start of the unpack, and cannot tell an archive that stops between
        two files from a whole one (lab, 2026-12-23)."""
        if request.headers.get("Content-Type") != "application/octet-stream":
            return _error(400, "invalid character 'b' looking for beginning of value")
        if request.headers.get("X-Incus-type") not in (None, "backup"):
            return _error(400, "not simulated: an import of another type")
        body = request.read()       # a body that raises on its way ends the request: nothing
        if not body:
            return _error(500, "EOF")
        files, cut = {}, False
        try:
            with tarfile.open(fileobj=io.BytesIO(body), mode="r:") as tar:
                first = tar.next()
                if first is None or first.name != INDEX:
                    return _error(400, "Backup is missing at index.yaml")
                index = yaml.safe_load(tar.extractfile(first).read())
                try:
                    for member in tar:
                        if member.isreg():
                            files[member.name] = tar.extractfile(member).read()
                            cut = cut or len(files[member.name]) < member.size
                        else:
                            files[member.name] = None
                except (tarfile.TarError, EOFError, OSError):
                    cut = True
        except (tarfile.TarError, yaml.YAMLError, AttributeError):
            return _error(400, "Error reading backup file info: archive/tar: invalid tar header")
        project = self._project(request)
        name = request.headers.get("X-Incus-name") or index["name"]
        location = request.url.params.get("target", self._answering(request))
        resources = {"storage_volumes": [f"/1.0/storage-pools/{pool}/volumes/custom/{name}"]}
        failure = None
        if (project, pool, name) in self.volumes:
            failure = (f'Create custom volume from backup: Volume "{name}" already exists in '
                       f'pool "{pool}"')
        elif "config" not in index:
            failure = ("Create custom volume from backup: Valid volume config not found in "
                       "index")
        elif cut or "backup/volume" not in files:
            failure = ("Create custom volume from backup: Error starting unpack: Failed to "
                       "run: tar -xf -: exit status 2 (tar: Unexpected EOF in archive)")
        elif isinstance(self.fail_import, dict):
            failure = self.fail_import.get(name)
        elif self.fail_import:
            failure = self.fail_import
        if failure is not None:
            return self._operation(IMPORTING, resources, err=failure, ok=False,
                                   location=location, project=project)
        data = files.get("backup/volume/data") or b""
        self.volumes[(project, pool, name)] = {
            "config": dict(index["config"]["volume"].get("config") or {}),
            "location": location,
            "data": data[:len(data) // 2] if self.half_import else data}
        answer = self._operation(IMPORTING, resources, location=location, project=project)
        if self.half_import:
            self.half_import = False
            self.operations.clear()
        return answer

    def _delete_volume(self, request, pool, name):
        key = (self._project(request), pool, name)
        if key not in self.volumes:
            return _error(404, "Storage volume not found")
        for instance in self.instances.values():
            for device in instance["devices"].values():
                if device.get("source") == name and device.get("pool") == pool:
                    return _error(400, "The storage volume is still in use")
        # Incus holds the request until an import of the volume ends, and then deletes it (Incus
        # 7.8, lab, 2026-12-23).
        for operation in self.operations.values():
            if operation["description"] == IMPORTING and operation["status"] == "Running" and any(
                    path.endswith(f"/custom/{name}") for paths in operation["resources"].values()
                    for path in paths):
                operation["status"] = "Success"
        del self.volumes[key]
        if self._lost("delete"):
            raise httpx.ReadError("the answer was lost")
        return _sync({})

    def _list_volume_snapshots(self, request, pool, name):
        volume = self.volumes.get((self._project(request), pool, name))
        if volume is None:
            return _error(404, "Storage volume not found")
        return _sync([{"name": f"{name}/{s}"} for s in volume.get("snapshots", {})])

    def _create_volume_snapshot(self, request, pool, name):
        volume = self.volumes.get((self._project(request), pool, name))
        if volume is None:
            return _error(404, "Storage volume not found")
        volume.setdefault("snapshots", {})[json.loads(request.content)["name"]] = \
            volume.get("data", b"")
        return self._operation("Creating storage volume snapshot")

    def _delete_volume_snapshot(self, request, pool, name, snapshot):
        volume = self.volumes.get((self._project(request), pool, name))
        if volume is None or snapshot not in volume.get("snapshots", {}):
            return _error(404, "Storage volume snapshot not found")
        del volume["snapshots"][snapshot]
        return self._operation("Deleting storage volume snapshot")

    def _export_volume(self, request, pool, name):
        """`direct_backup`: the answer is the archive. `self.cut_export` ends it early with the
        same 200, as Incus 7.8 did for a btrfs snapshot (lab, 2026-12-23)."""
        volume = self.volumes.get((self._project(request), pool, name))
        if volume is None:
            return _error(404, "Storage volume not found")
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            text = index_yaml(name, pool, self.pools[pool]["driver"],
                              volume.get("location", self.member), volume["config"])
            index = tarfile.TarInfo(INDEX)
            index.size = len(text)
            tar.addfile(index, io.BytesIO(text))
            root = tarfile.TarInfo("backup/volume")
            root.type = tarfile.DIRTYPE
            tar.addfile(root)
            data = tarfile.TarInfo("backup/volume/data")
            data.size = len(volume.get("data", b""))
            tar.addfile(data, io.BytesIO(volume.get("data", b"")))
            members_end = tar.offset
        # Incus ends an archive with two empty blocks and no padding to a record.
        archive = out.getvalue()[:members_end] + bytes(1024)
        return httpx.Response(200, content=archive[:1024] if self.cut_export else archive,
                              headers={"Content-Type": "application/octet-stream"})

    def _volume_state(self, request, pool, type_, name):
        project = self._project(request)
        if type_ == "custom":
            volume = self.volumes.get((project, pool, name))
            # Incus 7.5.1 looks for a custom volume's state on the member asked, whatever
            # ?target= says (gb and Rocket, 2026-11-04).
            if volume is None or volume.get("location", self.member) != self._answering(request):
                return _error(404, "Storage volume not found")
            size = volume["config"].get("size", "0GiB")
        else:
            instance = self.instances.get((project, name))
            if instance is None:
                return _error(404, "Instance not found")
            size = instance["devices"].get("root", {}).get("size", "0GiB")
        quota = int(size.removesuffix("GiB")) * GiB if size.endswith("GiB") else 0
        used = self.volume_used.get(name, 64 * 2**20)
        return _sync({"usage": {"total": quota, **({} if used is None else {"used": used})}})

    # -- instances ------------------------------------------------------------------------

    def _visible(self, instance):
        seen = {k: v for k, v in instance.items() if k != "address"}
        seen.setdefault("expanded_config", dict(seen["config"]))
        seen.setdefault("expanded_devices", dict(seen["devices"]))
        if instance["name"] in self.nic_names:
            seen["config"] = {**seen["config"], "volatile.eth0.hwaddr": "10:66:6a:00:00:01"}
        return seen

    def _list_instances(self, request):
        all_projects = request.url.params.get("all-projects") == "true"
        project = self._project(request)
        originals = [i for (p, _), i in self.instances.items() if all_projects or p == project]
        listed = [self._visible(i) for i in originals]
        if request.url.params.get("recursion") == "2":
            # Live state on every call: half a CPU-second and 1000 bytes more each time.
            self.state_calls += 1
            step = self.state_calls
            for instance, original in zip(listed, originals, strict=True):
                running = instance["status"] == "Running"
                instance["state"] = {
                    "status": instance["status"],
                    "cpu": {"usage": int(0.5e9 * step) if running else 0},
                    "memory": {"usage": 56 * 2**20 if running else 0},
                    "processes": 7 if running else 0,
                    "disk": {"root": {"usage": 300 * 2**20}},
                    "network": {"eth0": {"counters": {"bytes_received": 1000 * step,
                                                      "bytes_sent": 500 * step},
                                         "addresses": [{"family": "inet", "scope": "global",
                                                        "address": original["address"]}]},
                                "lo": {"counters": {"bytes_received": 99999,
                                                    "bytes_sent": 99999}}} if running else {}}
        return _sync(listed)

    def _create_instance(self, request):
        body = json.loads(request.content)
        project = self._project(request)
        if project not in self.projects:
            return _error(404, "Project not found")
        name = body["name"]
        if (project, name) in self.instances:
            return _error(409, "Instance already exists")
        failure = self.fail_create.get(name)
        source = body.get("source") or {}
        if source.get("type") == "copy":
            original = self.instances.get((project, source["source"]))
            if original is None:
                return _error(404, "Source instance not found")
            body = {**body, "config": {k: v for k, v in original["config"].items()
                                       if not k.startswith("volatile.")},
                    "devices": original["devices"]}
        if failure is None:
            self.instances[(project, name)] = self._instance(
                name, project, body.get("config"), body.get("devices"), body.get("type"))
            self.instances[(project, name)]["location"] = request.url.params.get(
                "target", self.member)
            self.instances[(project, name)]["profiles"] = body.get("profiles")
            self.instances[(project, name)]["source"] = body.get("source")
            self.instances[(project, name)]["ephemeral"] = body.get("ephemeral", False)
        return self._operation("Creating instance", {"instances": [f"/1.0/instances/{name}"]},
                               err=failure or "", ok=failure is None, project=project)

    def _get_instance(self, request, name):
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        return _sync(self._visible(instance), etag=f"i-{len(self.requests)}")

    def _delete_instance(self, request, name):
        key = (self._project(request), name)
        instance = self.instances.get(key)
        if instance is None:
            return _error(404, "Instance not found")
        if instance["status"] == "Running":
            return _error(400, "Instance is running")
        if "Deleting instance" not in self.hold:
            del self.instances[key]
        return self._operation("Deleting instance", {"instances": [f"/1.0/instances/{name}"]},
                               project=self._project(request))

    def _instance_state(self, request, name):
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        network = {}
        if instance["status"] == "Running":
            network = {"eth0": {"addresses": [
                {"family": "inet", "address": instance["address"], "netmask": "24",
                 "scope": "global"},
                {"family": "inet6", "address": "fe80::1", "netmask": "64", "scope": "link"}]}}
        running = instance["status"] == "Running"
        if running and name in self.nic_names:
            network = {self.nic_names[name]: {**network["eth0"], "hwaddr": "10:66:6a:00:00:01"}}
        elif running:
            network["eth0"].update(host_name="veth1a2b", state="up", mtu=1500)
            network["eth0"]["counters"] = {"bytes_received": 1000, "bytes_sent": 500,
                                           "packets_received": 10, "packets_sent": 5,
                                           "errors_received": 0, "errors_sent": 0,
                                           "packets_dropped_inbound": 2,
                                           "packets_dropped_outbound": 0}
        return _sync({"status": instance["status"], "network": network,
                      "pid": 4242 if running else 0, "processes": 7 if running else 0,
                      "cpu": {"usage": 123_000_000 if running else 0},
                      "memory": {"usage": 50 * 2**20 if running else 0,
                                 "usage_peak": 60 * 2**20, "total": 0},
                      "disk": {"root": {"usage": 300 * 2**20}}})

    def _change_state(self, request, name):
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        action = json.loads(request.content)["action"]
        description = {"start": "Starting instance", "stop": "Stopping instance",
                       "restart": "Restarting instance", "freeze": "Freezing instance",
                       "unfreeze": "Unfreezing instance"}[action]
        if description not in self.hold and action == "stop":
            self._stop((self._project(request), name))
        elif description not in self.hold:
            instance["status"] = "Frozen" if action == "freeze" else "Running"
        return self._operation(description, {"instances": [f"/1.0/instances/{name}"]},
                               project=self._project(request))

    def _port_forward(self, request, name):
        """Incus connects from inside the instance, and switches protocols once it has."""
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        if request.headers.get("Upgrade") != "tcp":
            return _error(400, "Missing or invalid upgrade header")
        body = json.loads(request.content)
        self.forwards.append((name, body["address"], body["port"]))
        if instance["status"] != "Running":
            return _error(500, "Instance is not running")
        answer = self.ports(name, body["address"], body["port"]) if self.ports else b""
        if answer is None:
            return _error(500, f"Failed connecting: dial tcp {body['address']}:{body['port']}: "
                               f"connect: connection refused")
        return httpx.Response(101, extensions={"network_stream": _Port(answer)})

    def _shut_in(self, instance):
        """Whether its one network device is on a bridge that lets nothing out, with an ACL that
        drops what it does not name, on both, as Incus needs them (lab/README.md)."""
        nics = [d for d in instance["devices"].values() if d["type"] == "nic"]
        if len(nics) != 1 or nics[0].get("network") not in self.networks:
            return False
        nic, config = nics[0], self.networks[nics[0]["network"]]["config"]
        acl = self.acls.get(nic.get("security.acls") or "")
        return (acl is not None and config.get("security.acls") == nic["security.acls"]
                and all(nic.get(f"security.acls.default.{way}.action") == "drop"
                        for way in ("egress", "ingress"))
                and config.get("ipv4.nat") == "false" and config.get("ipv6.address") == "none"
                and acl["egress"][:1] == [{
                    "action": "drop", "state": "enabled",
                    "destination": config["ipv4.address"].partition("/")[0] + "/32"}])

    def _canary_says(self, instance, command):
        """What the canary's script prints, in the words of BusyBox (lab, 2026-12-23)."""
        _, inside, gateway, outside, member, port, resolver, other, _, _, neighbour = command[3:14]
        silence = "Operation timed out"
        said = {
            "control": ("0", f"Server: {gateway} Address: {gateway}:53 Name: {inside} "
                             f"Address: {gateway}"),
            "outside": ("1", f"Server: {gateway} Address: {gateway}:53 ** server can't find "
                             f"{outside}: REFUSED"),
            "member": ("1", f"nc: {member} ({member}:{port}): {silence}"),
            "gateway": ("1", f"nc: {gateway} ({gateway}:22): {silence}"),
            "resolver": ("1", ";; connection timed out; no servers could be reached")}
        if other:
            said["other"] = ("1", "")
        if neighbour:
            said["neighbour"] = ("1", f"nc: {neighbour} ({neighbour}:9): {silence}")
        if not (self.isolated and self._shut_in(instance)):
            said |= {"member": ("0", f"{member} ({member}:{port}) open"),
                     "gateway": ("1", ""),
                     "resolver": ("0", f"Server: {resolver} Name: {inside} Address: {resolver}")}
        if self.canary:
            said = self.canary(said)
        return "".join(f"{key}|{code}|{text}\n" for key, (code, text) in said.items())

    def _push_file(self, request, name):
        project = self._project(request)
        if (project, name) not in self.instances:
            return _error(404, "Instance not found")
        path = request.url.params["path"]
        self.files[(project, name, path)] = {
            "content": request.content, "mode": request.headers.get("X-Incus-mode"),
            "uid": request.headers.get("X-Incus-uid"), "gid": request.headers.get("X-Incus-gid")}
        return _sync({})

    def _exec(self, request, name):
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        if instance["status"] != "Running":
            return _error(400, "Instance is not running")
        command = json.loads(request.content)["command"]
        self.execs.append((name, command))
        ruled = self.exec_rules(name, command) if self.exec_rules else None
        if ruled is not None:
            code, stderr, stdout = (*ruled, "")[:3]
        elif command[3:4] == ["corral-canary"]:
            code, stderr, stdout = 0, "", self._canary_says(instance, command)
        else:
            returns = self.exec_returns.get(name, [0])
            code, stderr, stdout = (returns.pop(0) if len(returns) > 1 else returns[0]), "", ""
        log = f"/1.0/instances/{name}/logs/exec-output/exec_{len(self.execs)}"
        output = {"1": f"{log}.stdout", "2": f"{log}.stderr"}
        self.logs |= {output["1"]: stdout, output["2"]: stderr}
        # Measured on Incus 7.8 (lab/README.md, "Schedule, `pre` and prune for backups"): these
        # two codes fail the operation, also when a shell inside returns them.
        failure = {126: "Command not executable", 127: "Command not found"}.get(code, "")
        return self._operation("Executing command", {"instances": [f"/1.0/instances/{name}"]},
                               err=failure, ok=not failure, project=self._project(request),
                               metadata={"return": code, "output": output})

    def _exec_log(self, request, name, file):
        text = self.logs.get(request.url.path)
        if text is None:
            return _error(404, "Log not found")
        end = re.fullmatch(r"bytes=-(\d+)", request.headers.get("Range", ""))
        if end is None:
            return httpx.Response(200, text=text)
        return httpx.Response(206, content=text.encode()[-int(end[1]):])

    def _delete_exec_log(self, request, name, file):
        if self.logs.pop(request.url.path, None) is None:
            return _error(404, "Log not found")
        return _sync({})

    def _console(self, request, name):
        if (self._project(request), name) not in self.instances:
            return _error(404, "Instance not found")
        return httpx.Response(200, text=f"booting {name}\nready\n")

    def _list_logs(self, request, name):
        if (self._project(request), name) not in self.instances:
            return _error(404, "Instance not found")
        return _sync([f"/1.0/instances/{name}/logs/{log}" for log in ("lxc.log", "lxc.conf")])

    def _instance_log(self, request, name, log):
        if (self._project(request), name) not in self.instances or log not in ("lxc.log",
                                                                               "lxc.conf"):
            return _error(404, "Not found")
        if log == "lxc.conf":
            return httpx.Response(200, text="lxc.environment = TOKEN=s3cr3t\n")
        return httpx.Response(200, text=f"lxc {name} 20261013 WARN start\x1b[0m\n")

    def _list_images(self, request):
        if self.images_error:
            return _error(500, self.images_error)
        if request.url.params.get("all-projects") == "true":
            return _sync(self.images)
        return _sync([i for i in self.images if i["project"] == self._project(request)])

    def _pull_image(self, request):
        project = self._project(request)
        if project not in self.projects:
            return _error(404, "Project not found")
        source = json.loads(request.content)["source"]
        self.images.append({
            "fingerprint": f"{len(self.images):064x}", "project": project, "size": 1,
            "type": source["image_type"], "cached": False, "auto_update": True,
            "aliases": [], "update_source": source, "properties": {},
            "created_at": None, "last_used_at": None})
        return self._operation("Downloading image")

    def _delete_image(self, request, fingerprint):
        found = [i for i in self.images
                 if i["fingerprint"] == fingerprint and i["project"] == self._project(request)]
        if not found:
            return _error(404, "Image not found")
        self.images.remove(found[0])
        return self._operation("Deleting image")

    def _patch_warning(self, request, uuid):
        warning = next((w for w in self.warnings if w["uuid"] == uuid), None)
        if warning is None:
            return _error(404, "Warning not found")
        warning["status"] = json.loads(request.content)["status"]
        return _sync({})

    def _list_snapshots(self, request, name):
        return _sync(self.snapshots.get((self._project(request), name), []))

    def _create_snapshot(self, request, name):
        key = (self._project(request), name)
        if key not in self.instances:
            return _error(404, "Instance not found")
        body = json.loads(request.content)
        self.snapshots.setdefault(key, []).append(
            {"name": body["name"], "created_at": "2026-10-13T00:00:00Z", "stateful": False})
        return self._operation("Snapshotting instance")

    def _delete_snapshot(self, request, name, snapshot):
        key = (self._project(request), name)
        listed = self.snapshots.get(key, [])
        if not any(s["name"] == snapshot for s in listed):
            return _error(404, "Snapshot not found")
        self.snapshots[key] = [s for s in listed if s["name"] != snapshot]
        return self._operation("Deleting snapshot")

    def _post_instance(self, request, name):
        """Rename, or migrate to `?target=`. Both refused while running, as Incus does."""
        key = (self._project(request), name)
        instance = self.instances.get(key)
        if instance is None:
            return _error(404, "Instance not found")
        if instance["status"] == "Running":
            return _error(400, "Renaming or migrating a running instance is not allowed")
        body = json.loads(request.content)
        if body.get("migration"):
            instance["location"] = request.url.params["target"]
            return self._operation("Migrating instance")
        del self.instances[key]
        instance["name"] = body["name"]
        self.instances[(key[0], body["name"])] = instance
        return self._operation("Renaming instance")

    def _list_backups(self, request, name):
        key = (self._project(request), name)
        if key not in self.instances:
            return _error(404, "Instance not found")
        return _sync(self.backups.get(key, []))

    def _create_backup(self, request, name):
        key = (self._project(request), name)
        body = json.loads(request.content)
        self.backups.setdefault(key, []).append(
            {"name": body["name"], "created_at": "2026-10-13T10:00:00Z",
             "expires_at": body["expires_at"], "instance_only": body["instance_only"]})
        return self._operation("Backing up instance")

    def _delete_backup(self, request, name, backup):
        listed = self.backups.get((self._project(request), name), [])
        if not any(b["name"] == backup for b in listed):
            return _error(404, "Backup not found")
        listed[:] = [b for b in listed if b["name"] != backup]
        return self._operation("Deleting backup")

    def _export_backup(self, request, name, backup):
        listed = self.backups.get((self._project(request), name), [])
        if not any(b["name"] == backup for b in listed):
            return _error(404, "Backup not found")
        return httpx.Response(200, content=b"\x1f\x8b" + b"tarball" * 1000,
                              headers={"Content-Type": "application/octet-stream"})

    def _console_vga(self, request, name):
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        if json.loads(request.content).get("type") != "vga" or \
                instance["type"] != "virtual-machine":
            return _error(400, "VGA console is only supported by virtual machines")
        return self._operation("Showing console", metadata={
            "fds": {"0": "data-secret", "control": "control-secret"}})

    def _rebuild(self, request, name):
        instance = self.instances.get((self._project(request), name))
        if instance is None:
            return _error(404, "Instance not found")
        self.rebuilt.append((name, json.loads(request.content)["source"]))
        return self._operation("Rebuilding instance")

    def _put_instance(self, request, name):
        key = (self._project(request), name)
        instance = self.instances.get(key)
        if instance is None:
            return _error(404, "Instance not found")
        body = json.loads(request.content)
        if "restore" in body:
            if not any(s["name"] == body["restore"] for s in self.snapshots.get(key, [])):
                return _error(400, "Snapshot not found")
            self.restored.append((name, body["restore"]))
            return self._operation("Restoring snapshot")
        config = dict(body.get("config") or {})
        dropped = [k for k in instance["config"] if k.startswith("volatile.") and k not in config]
        if dropped:
            # What Incus answers when a PUT leaves out a volatile key (measured 2026-10-13).
            return self._operation("Updating instance", ok=False,
                                   err="Volatile idmap keys can't be deleted by the user")
        for device_name, device in (body.get("devices") or {}).items():
            if device.get("type") == "disk" and device.get("pool") and device.get("source") \
                    and (key[0], device["pool"], device["source"]) not in self.volumes:
                # On a running instance Incus also drops the mount it had (lab, 2026-12-23).
                return _error(404, f'Failed add validation for device "{device_name}": Failed '
                                   f'loading custom volume: Storage volume not found')
        if name in self.fail_update:
            return self._operation("Updating instance", ok=False, err=self.fail_update[name])
        if name in self.ignore_update:
            return self._operation("Updating instance")     # it says done, and nothing changed
        instance["config"] = config
        instance["devices"] = dict(body.get("devices") or {})
        return self._operation("Updating instance")

    def _read_file(self, request, name):
        project = self._project(request)
        if (project, name) not in self.instances:
            return _error(404, "Instance not found")
        path = request.url.params["path"].rstrip("/")
        found = self.files.get((project, name, path))
        if found is not None and path.startswith(("/sys/", "/proc/")):
            return _pseudo_file(found["content"])
        if found is not None:
            return httpx.Response(200, content=found["content"], headers={
                "X-Incus-type": "file", "X-Incus-mode": found["mode"] or "0644",
                "X-Incus-uid": found["uid"] or "0", "X-Incus-gid": found["gid"] or "0"})
        prefix = path + "/"
        entries = sorted({key[2][len(prefix):].split("/")[0] for key in self.files
                          if key[:2] == (project, name) and key[2].startswith(prefix)})
        if entries or path in ("/etc", "/etc/caddy"):
            return httpx.Response(200, json={"type": "sync", "metadata": entries},
                                  headers={"X-Incus-type": "directory"})
        return _error(404, "Path not found")

    def _delete_file(self, request, name):
        key = (self._project(request), name, request.url.params["path"])
        if key not in self.files:
            return _error(404, "Path not found")
        del self.files[key]
        return _sync({})

    def _list_operations(self, request):
        """Every operation of the project, by state. Each member lists the others' too."""
        listed: dict[str, list] = {}
        for operation in self.operations.values():
            if operation["project"] == self._project(request):
                listed.setdefault(operation["status"].lower(), []).append(dict(operation))
        return _sync(listed)

    def _get_operation(self, request, op_id):
        operation = self.operations.get(op_id)
        if operation is None or operation["description"] in self.vanish:
            return _error(404, "Operation not found")
        return _sync(operation)

    def _wait(self, request, op_id):
        operation = self.operations.get(op_id)
        if operation is None or operation["description"] in self.vanish:
            return _error(404, "Operation not found")
        if operation["status"] == "Running" and operation["description"] in self.end_on_wait:
            operation["status"] = "Success"
        if operation["status"] == "Running" and operation["description"] in self.fail_on_wait:
            # A failed import takes its volume with it (lab, 2026-12-23).
            operation["status"] = "Failure"
            operation["err"] = self.fail_on_wait[operation["description"]]
            for path in operation["resources"].get("storage_volumes") or []:
                _, pool, _, _, name = path.removeprefix("/1.0/").split("/")
                self.volumes.pop((operation["project"], pool, name), None)
        return _sync(operation)
