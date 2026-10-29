#!/usr/bin/env python3
"""
Record real Incus responses as the client's test fixtures (PLAN 1.3: "tested against a recorded
fixture and against the lab"). Raw httpx, not corral's client, so the fixtures are what Incus
said rather than what the client expects. Re-run after an Incus upgrade and diff the result.

Usage: lab/record-incus-fixtures.py https://192.0.2.10:18443 ~/.config/corral-lab
Writes backend/tests/infrastructure/incus/fixtures/*.json.
"""

import json
import pathlib
import ssl
import sys
import time

import httpx

URL, CREDS = sys.argv[1], pathlib.Path(sys.argv[2]).expanduser()
OUT = pathlib.Path(__file__).resolve().parents[1] / "backend/tests/infrastructure/incus/fixtures"
ctx = ssl.create_default_context(cafile=str(CREDS / "server.crt"))
ctx.check_hostname = False
ctx.load_cert_chain(CREDS / "client.crt", CREDS / "client.key")
c = httpx.Client(base_url=URL, verify=ctx, timeout=120)
P = {"project": "default"}
IMAGE = {"type": "image", "protocol": "simplestreams",
         "server": "https://images.linuxcontainers.org", "alias": "debian/13"}


def save(name, response):
    body = response.json()
    record = {"http_status": response.status_code, "etag": response.headers.get("etag"),
              "body": body}
    (OUT / f"{name}.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"{name}: HTTP {response.status_code} {body.get('type')}")
    return body


def wait(op, timeout=120):
    return c.get(f"{op}/wait", params={"timeout": timeout})


for name in ("fx-web", "fx-other"):
    c.put(f"/1.0/instances/{name}/state", params=P, json={"action": "stop", "force": True})
time.sleep(3)
for name in ("fx-web", "fx-other"):
    c.delete(f"/1.0/instances/{name}", params=P)
c.delete("/1.0/storage-pools/default/volumes/custom/fx-data", params=P)
time.sleep(3)

save("server", c.get("/1.0"))
save("cluster_members", c.get("/1.0/cluster/members", params={"recursion": 1}))
save("project_default", c.get("/1.0/projects/default"))
save("project_unknown", c.get("/1.0/projects/nope"))
save("member_unknown", c.get("/1.0/cluster/members/nope"))
save("volume_create", c.post("/1.0/storage-pools/default/volumes", params=P, json={
    "name": "fx-data", "type": "custom",
    "config": {"size": "64MiB", "user.corral.stack": "11111111-1111-4111-8111-111111111111",
               "user.corral.volume": "data"}}))
save("volume_get", c.get("/1.0/storage-pools/default/volumes/custom/fx-data", params=P))
body = save("instance_create", c.post("/1.0/instances", params=P, json={
    "name": "fx-web", "type": "container", "source": IMAGE,
    "config": {"user.corral.stack": "11111111-1111-4111-8111-111111111111",
               "user.corral.service": "web", "user.corral.revision": "1"}}))
save("operation_wait_success", wait(body["operation"]))
body = c.post("/1.0/instances", params=P, json={"name": "fx-other", "type": "container",
                                                 "source": IMAGE}).json()
wait(body["operation"])
save("instance_get", c.get("/1.0/instances/fx-web", params=P))
save("instance_get_unmanaged", c.get("/1.0/instances/fx-other", params=P))
save("instance_list", c.get("/1.0/instances", params={**P, "recursion": 1}))
save("instance_not_found", c.get("/1.0/instances/nope", params=P))
save("instance_patch_stale_etag", c.patch("/1.0/instances/fx-web", params=P,
                                          json={"config": {"user.x": "1"}},
                                          headers={"If-Match": '"stale"'}))
body = save("instance_start", c.put("/1.0/instances/fx-web/state", params=P,
                                    json={"action": "start"}))
save("operation_wait_running", wait(body["operation"], timeout=0))
wait(body["operation"])
save("instance_delete_running", c.delete("/1.0/instances/fx-web", params=P))
body = c.put("/1.0/instances/fx-other/state", params=P, json={"action": "stop"}).json()
save("operation_wait_failure", wait(body["operation"]))
save("create_in_unknown_project", c.post("/1.0/instances", params={"project": "nope"},
                                         json={"name": "x", "source": {"type": "none"}}))
c.put("/1.0/instances/fx-web/state", params=P, json={"action": "stop", "force": True})
time.sleep(3)
body = save("instance_delete", c.delete("/1.0/instances/fx-web", params=P))
done = wait(body["operation"])
time.sleep(10)
save("operation_vanished", c.get(body["operation"]))
save("volume_delete", c.delete("/1.0/storage-pools/default/volumes/custom/fx-data", params=P))
c.delete("/1.0/instances/fx-other", params=P)
