#!/bin/bash
# ADR 0016 on a lab member: the live monitor's stream, read for a few samples while an instance
# burns one CPU, with the numbers it reports for the member and the instances. Run as root on the
# VM, with the admin's Kerberos password on stdin. Uses mon-probe and mon-oci if they exist.
set -uo pipefail
IFS= read -r PW
DOMAIN=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["domain"])')
U="https://corral.${DOMAIN}:7443"; CA=/usr/local/share/ca-certificates/corral-ca.crt; JAR=$(mktemp)
incus launch images:debian/13 mon-burn -c limits.cpu=2 </dev/null >/dev/null 2>&1; sleep 3
incus exec mon-burn -- systemd-run --unit burn sh -c "while :; do :; done" >/dev/null 2>&1
curl -s --cacert "$CA" -c "$JAR" -H "Origin: $U" -H "Content-Type: application/json" --data-binary @- "$U/api/v1/auth/login" >/dev/null <<JSON
{"username": "${ADMIN:-ana}", "password": "$PW"}
JSON
SESSION=$(awk '$6=="corral_session"{print $7}' "$JAR") CA=$CA U=$U /opt/corral/venv/bin/python3 - <<'PY'
import json, os, ssl, time
from websockets.sync.client import connect
ctx = ssl.create_default_context(cafile=os.environ["CA"]); U = os.environ["U"]
headers = {"Cookie": f"corral_session={os.environ['SESSION']}", "Origin": U}
with connect(U.replace("https://", "wss://") + "/api/v1/monitor/stream", ssl=ctx,
             additional_headers=headers) as ws:
    first = json.loads(ws.recv(timeout=10))
    print("history:", len(first["samples"]), "samples, interval", first["interval"])
    t0 = time.time()
    for _ in range(6):
        sample = json.loads(ws.recv(timeout=10))["sample"]
        print(f"+{time.time()-t0:.1f}s status {sample['status']}")
        for name, m in sample["members"].items():
            mem = f"{m.get('memory_used', 0)/2**30:.2f}/{m.get('memory_total', 0)/2**30:.2f} GiB" if m.get("memory_total") else "?"
            print(f"   member {name}: {m['status']} cpu {m.get('instances_cpu')} of {m.get('threads')} threads, mem {mem}, running {m.get('running')}, net {m.get('network')}")
        for key, i in sorted(sample["instances"].items()):
            cpu = "None" if i["cpu"] is None else f"{i['cpu']:.2f}"
            print(f"   {key}: cpu {cpu}/{i['cpus']} mem {(i['memory_used'] or 0)/2**20:.0f} MiB rx {i['rx']} procs {i['processes']}")
PY
incus delete -f mon-burn
