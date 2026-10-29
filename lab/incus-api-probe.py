#!/usr/bin/env python3
"""
Questions the Incus client's design depends on (PLAN 1.3), asked of a lab member over REST:

1. Does DELETE honour If-Match (ETag)? If it does, the ownership guard (ADR 0009) can re-read
   the keys and delete in one step that fails if anything changed in between.
2. What does `/1.0/operations/<id>/wait?timeout=` return while the operation is still running?
3. What do errors look like: an unknown instance, an unknown project, a bad request?
4. Which names does the server certificate carry?

Usage: lab/incus-api-probe.py https://192.0.2.10:18443 ~/.config/corral-lab
"""

import json
import pathlib
import ssl
import sys
import time

import httpx

URL, CREDS = sys.argv[1], pathlib.Path(sys.argv[2]).expanduser()
ctx = ssl.create_default_context(cafile=str(CREDS / "server.crt"))
ctx.check_hostname = False
ctx.load_cert_chain(CREDS / "client.crt", CREDS / "client.key")
c = httpx.Client(base_url=URL, verify=ctx, timeout=120)
P = {"project": "default"}


def show(label, r):
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
    keep = {k: body.get(k) for k in ("type", "status", "status_code", "error_code", "error")} \
        if isinstance(body, dict) else body
    print(f"{label}: HTTP {r.status_code} etag={r.headers.get('etag')} {json.dumps(keep)}")
    return body


def wait(op):
    return c.get(f"{op}/wait", params={"timeout": 120}).json()["metadata"]


print("server cert:", ssl._ssl._test_decode_cert(str(CREDS / "server.crt")).get("subjectAltName"))

# --- objects to play with
for name in ("probe-a", "probe-b"):
    c.delete(f"/1.0/instances/{name}", params=P)
c.delete("/1.0/storage-pools/default/volumes/custom/probe-v", params=P)
time.sleep(2)
r = c.post("/1.0/storage-pools/default/volumes", params=P,
           json={"name": "probe-v", "type": "custom", "config": {"size": "64MiB",
                                                                 "user.corral.stack": "s1"}})
show("create volume", r)
for name in ("probe-a", "probe-b"):
    r = c.post("/1.0/instances", params=P, json={
        "name": name, "type": "container",
        "source": {"type": "image", "protocol": "simplestreams",
                   "server": "https://images.linuxcontainers.org", "alias": "debian/13"},
        "config": {"user.corral.stack": "s1"}})
    print(f"create {name}:", wait(show(f"create {name}", r)["operation"])["status"])

# --- 1. ETag / If-Match
r = c.get("/1.0/instances/probe-a", params=P)
etag = r.headers.get("etag")
show("GET instance", r)
r = c.patch("/1.0/instances/probe-a", params=P, json={"config": {"user.x": "1"}},
            headers={"If-Match": '"stale"'})
show("PATCH instance, stale If-Match", r)
r = c.delete("/1.0/instances/probe-a", params=P, headers={"If-Match": '"stale"'})
body = show("DELETE instance, stale If-Match", r)
if body.get("type") == "async":
    print("  -> delete op:", wait(body["operation"]))
r = c.get("/1.0/instances/probe-a", params=P)
show("GET instance after stale DELETE", r)
r = c.delete("/1.0/instances/probe-b", params=P, headers={"If-Match": etag or '"x"'})
body = show("DELETE other instance with probe-a's etag", r)
if body.get("type") == "async":
    print("  -> delete op:", wait(body["operation"])["status"])
r = c.get("/1.0/storage-pools/default/volumes/custom/probe-v", params=P)
vetag = r.headers.get("etag")
show("GET volume", r)
r = c.delete("/1.0/storage-pools/default/volumes/custom/probe-v", params=P,
             headers={"If-Match": '"stale"'})
show("DELETE volume, stale If-Match", r)
show("GET volume after stale DELETE",
     c.get("/1.0/storage-pools/default/volumes/custom/probe-v", params=P))
r = c.delete("/1.0/storage-pools/default/volumes/custom/probe-v", params=P,
             headers={"If-Match": vetag})
show("DELETE volume, current If-Match", r)

# --- 2. wait with a timeout shorter than the operation (probe-a was deleted above)
r = c.post("/1.0/instances", params=P, json={
    "name": "probe-a", "type": "container",
    "source": {"type": "image", "protocol": "simplestreams",
               "server": "https://images.linuxcontainers.org", "alias": "debian/13"}})
wait(r.json()["operation"])
r = c.put("/1.0/instances/probe-a/state", params=P, json={"action": "start"})
op = r.json()["operation"]
t0 = time.monotonic()
r = c.get(f"{op}/wait", params={"timeout": 0})
show("wait timeout=0 on a running start", r)
print(f"  metadata.status: {(r.json().get('metadata') or {}).get('status')} "
      f"after {time.monotonic() - t0:.2f}s")
r = c.put("/1.0/instances/probe-a/state", params=P, json={"action": "stop", "timeout": 30})
op = r.json()["operation"]
c.post(f"/1.0/instances/probe-a/exec", params=P, json={"command": ["sh", "-c", "trap '' TERM; sleep 60"],
       "wait-for-websocket": False, "record-output": False})
t0 = time.monotonic()
r = c.get(f"{op}/wait", params={"timeout": 2})
show("wait timeout=2 on a graceful stop", r)
print(f"  metadata.status: {(r.json().get('metadata') or {}).get('status')} "
      f"after {time.monotonic() - t0:.2f}s")
wait(op)

# --- 3. errors
show("unknown instance", c.get("/1.0/instances/nope", params=P))
show("unknown project", c.get("/1.0/instances", params={"project": "nope"}))
show("no project param (silently default?)", c.get("/1.0/instances/probe-a"))
show("bad request", c.post("/1.0/instances", params=P, json={"name": "Bad_Name"}))
show("unknown target", c.get("/1.0/instances", params={**P, "target": "nope"}))

c.put("/1.0/instances/probe-a/state", params=P, json={"action": "stop", "force": True})
time.sleep(5)
print("cleanup:", show("delete probe-a", c.delete("/1.0/instances/probe-a", params=P))["type"])
