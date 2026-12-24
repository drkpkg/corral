"""
/api/v1/cluster: register the cluster, and read its members, pools and inventory (PLAN 1.4).

Reads are live from Incus. A read that could not be made comes back as `"status": "unknown"`
with HTTP 200: unknown is a state to show, not an error to hide (ADR 0005).
"""

from flask import Response, g, jsonify, request

from api import api_v1
from domains.cluster import images, joining, observation, pools, registration, trust, warnings
from domains.cluster.connection import incus_for, registered_cluster
from domains.stacks import service as stacks
from shared.auth import require_role
from shared.problem_details import ProblemDetailError


def _body(*required: str) -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ProblemDetailError(400, "Expected a JSON object")
    missing = [name for name in required if not body.get(name)]
    if missing:
        raise ProblemDetailError(422, "Missing fields", ", ".join(missing))
    return body


@api_v1.post("/cluster/certificate-probe")
@require_role("admin")
def probe_certificate():
    """The certificate a member presents, to confirm by fingerprint before registering."""
    return jsonify(registration.probe(_body("address")["address"]))


@api_v1.post("/cluster")
@require_role("admin")
def register_cluster():
    body = _body("name", "addresses", "server_certificate", "client_certificate", "client_key")
    cluster = registration.register(
        name=body["name"], addresses=body["addresses"], server_cert=body["server_certificate"],
        client_cert=body["client_certificate"], client_key=body["client_key"],
        domain=body.get("domain"), principal=g.principal.name,
        stack_pool=body.get("stack_pool"), stack_network=body.get("stack_network"))
    return jsonify(registration.describe(cluster)), 201


@api_v1.get("/cluster")
@require_role("viewer")
def get_cluster():
    return jsonify(registration.describe(registered_cluster()))


@api_v1.put("/cluster/settings")
@require_role("admin")
def update_cluster_settings():
    cluster = registered_cluster(lock=True)
    return jsonify(registration.describe(registration.update_settings(cluster, _body())))


@api_v1.post("/cluster/members/<member>/ingress")
@require_role("admin")
def enable_ingress(member):
    """Store the member's ingress stack from its template and return its plan, to read and
    apply like any other (ADR 0007)."""
    from domains.ingress import service as ingress
    from domains.stacks.service import describe_plan
    return jsonify(describe_plan(ingress.enable(member, g.principal.name))), 201


@api_v1.get("/cluster/members/<member>/ingress/ca.crt")
@require_role("viewer")
def ingress_ca(member):
    from flask import Response

    from domains.ingress import service as ingress
    return Response(ingress.ca_root(member), mimetype="application/x-x509-ca-cert",
                    headers={"Content-Disposition":
                             f'attachment; filename="corral-ingress-{member}.crt"'})


@api_v1.get("/cluster/members")
@require_role("viewer")
def cluster_members():
    cluster = registered_cluster()
    with incus_for(cluster) as incus:
        view = observation.members(incus)
    registration.learn_addresses(cluster, view.get("members") or [])
    return jsonify(view)


@api_v1.get("/cluster/join")
@require_role("viewer")
def join_options():
    with incus_for(registered_cluster()) as incus:
        return jsonify(joining.options(incus))


@api_v1.post("/cluster/join")
@require_role("admin")
def join_member():
    """A join token, shown once, and the command for the new server (ADR 0001)."""
    body = _body("name", "address")
    with incus_for(registered_cluster()) as incus:
        result = joining.add(incus, name=body["name"], address=body["address"],
                             config=body.get("member_config", []), base_url=request.host_url)
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response, 201


@api_v1.delete("/cluster/join/<name>")
@require_role("admin")
def revoke_join(name):
    with incus_for(registered_cluster()) as incus:
        joining.revoke(incus, name)
    return "", 204


@api_v1.get("/cluster/join.sh")
def join_script():
    """Public on purpose: the new server has no way to sign in. The file holds no secret, and the
    command checks its sha256 before it runs (domains/cluster/joining.py)."""
    return Response(joining.SCRIPT, mimetype="text/x-shellscript",
                    headers={"Content-Disposition": 'attachment; filename="corral-join.sh"'})


@api_v1.get("/cluster/pools")
@require_role("viewer")
def cluster_pools():
    with incus_for(registered_cluster()) as incus:
        return jsonify(observation.pools(incus))


@api_v1.get("/cluster/inventory")
@require_role("viewer")
def cluster_inventory():
    with incus_for(registered_cluster()) as incus:
        return jsonify(observation.inventory(incus, stacks.names_of))


@api_v1.put("/cluster/pools/<pool>/members/<member>/backing")
@require_role("admin")
def set_pool_backing(pool, member):
    row = pools.record_backing(pool, member, _body("dir_pool")["dir_pool"], g.principal.name)
    return jsonify({"pool": row.pool, "member": row.member, "dir_pool": row.dir_pool,
                    "recorded_by": row.recorded_by})


@api_v1.post("/cluster/pools/<pool>/members/<member>/grow")
@require_role("admin")
def grow_pool(pool, member):
    return jsonify(pools.grow(pool, member, _body("size")["size"]))


@api_v1.get("/cluster/warnings")
@require_role("viewer")
def cluster_warnings():
    return jsonify(warnings.listed())


@api_v1.post("/cluster/warnings/<uuid>/acknowledge")
@require_role("operator")
def acknowledge_warning(uuid):
    warnings.acknowledge(uuid)
    return jsonify(warnings.listed())


@api_v1.get("/cluster/images")
@require_role("viewer")
def cluster_images():
    return jsonify(images.listed())


@api_v1.get("/cluster/images/remote")
@require_role("viewer")
def remote_images():
    return jsonify(images.remote(refresh=request.args.get("refresh") == "1"))


@api_v1.post("/cluster/images")
@require_role("admin")
def pull_image():
    return jsonify(images.pull(_body("project", "image")))


@api_v1.delete("/cluster/images/<project>/<fingerprint>")
@require_role("admin")
def delete_image(project, fingerprint):
    return jsonify(images.delete(project, fingerprint))


@api_v1.get("/cluster/certificates")
@require_role("admin")
def cluster_certificates():
    return jsonify(trust.listed())
