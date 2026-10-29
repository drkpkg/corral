#!/usr/bin/env python3
"""
Record what the cluster domain reads (PLAN 1.4): pools, their member-specific config and
resources, every project's volumes and instances, volume state, and a pool grow and shrink.

Expects lab VM 2 prepared as in lab/README.md: pools `default` (btrfs on a disk), `dirpool`
(dir, like the LAN server's) and `looppool` (btrfs on a loop file), a project `team-b` with a
custom volume, an instance `gb-like` on `dirpool`, and a custom volume `nosize` without a quota.

Usage: lab/record-cluster-fixtures.py https://192.0.2.10:18443 ~/.config/corral-lab
"""

import json
import pathlib
import ssl
import sys

import httpx

URL, CREDS = sys.argv[1], pathlib.Path(sys.argv[2]).expanduser()
OUT = pathlib.Path(__file__).resolve().parents[1] / "backend/tests/infrastructure/incus/fixtures"
ctx = ssl.create_default_context(cafile=str(CREDS / "server.crt"))
ctx.check_hostname = False
ctx.load_cert_chain(CREDS / "client.crt", CREDS / "client.key")
c = httpx.Client(base_url=URL, verify=ctx, timeout=60)
M = "corral-lab-2"


def save(name, response):
    body = response.json()
    record = {"http_status": response.status_code, "etag": response.headers.get("etag"),
              "body": body}
    (OUT / f"{name}.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"{name}: HTTP {response.status_code} {body.get('type')}")


save("pools", c.get("/1.0/storage-pools", params={"recursion": 1}))
for pool in ("default", "dirpool", "looppool"):
    save(f"pool_{pool}", c.get(f"/1.0/storage-pools/{pool}", params={"target": M}))
    save(f"pool_{pool}_resources", c.get(f"/1.0/storage-pools/{pool}/resources",
                                         params={"target": M}))
    save(f"pool_{pool}_volumes", c.get(f"/1.0/storage-pools/{pool}/volumes",
                                       params={"recursion": 1, "all-projects": "true"}))
save("instances_all_projects", c.get("/1.0/instances",
                                     params={"recursion": 1, "all-projects": "true"}))
save("projects", c.get("/1.0/projects", params={"recursion": 1}))
for pool, vtype, name, project in (
    ("dirpool", "container", "gb-like", "default"),
    ("looppool", "custom", "nosize", "default"),
    ("default", "custom", "b-data", "team-b"),
):
    save(f"state_{pool}_{name}", c.get(f"/1.0/storage-pools/{pool}/volumes/{vtype}/{name}/state",
                                       params={"project": project, "target": M}))
image = next(v["name"] for v in c.get("/1.0/storage-pools/default/volumes",
                                      params={"recursion": 1}).json()["metadata"]
             if v["type"] == "image")
save("state_image_volume", c.get(f"/1.0/storage-pools/default/volumes/image/{image}/state",
                                 params={"project": "default", "target": M}))
current = c.get("/1.0/storage-pools/looppool", params={"target": M})
save("pool_grow", c.patch("/1.0/storage-pools/looppool", params={"target": M},
                          json={"config": {"size": "6GiB"}},
                          headers={"If-Match": current.headers["etag"]}))
save("pool_looppool_grown", c.get("/1.0/storage-pools/looppool", params={"target": M}))
save("pool_shrink", c.patch("/1.0/storage-pools/looppool", params={"target": M},
                            json={"config": {"size": "5GiB"}}))
save("pool_size_without_target", c.patch("/1.0/storage-pools/looppool",
                                         json={"config": {"size": "7GiB"}}))
