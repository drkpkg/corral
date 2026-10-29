#!/bin/bash
# ADR 0015 on a lab member, after corral-setup: a hand-made container managed through the API
# (state, config, snapshots, console), its terminal driven through corral's websocket, and its
# deletion. Run as root on the VM, with the admin's Kerberos password on stdin.
set -uo pipefail
IFS= read -r PW
ADMIN=${ADMIN:-ana}
DOMAIN=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["domain"])')
U="https://corral.${DOMAIN}:7443"
CA=/usr/local/share/ca-certificates/corral-ca.crt
JAR=$(mktemp)
NAME=hand-made
incus delete -f "$NAME" 2>/dev/null
incus launch images:debian/13 "$NAME" -c limits.memory=256MiB </dev/null >/dev/null && echo "made $NAME by hand"

CSRF=$(curl -s --cacert "$CA" -c "$JAR" -H "Origin: $U" -H "Content-Type: application/json" \
    --data-binary @- "$U/api/v1/auth/login" <<JSON | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])'
{"username": "$ADMIN", "password": "$PW"}
JSON
)
api() { curl -s --cacert "$CA" -b "$JAR" -H "Origin: $U" -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" "$@"; }
I="$U/api/v1/instances/default/$NAME"
show() { python3 -c 'import json,sys; d=json.load(sys.stdin); print("  ", {k: d.get(k) for k in ("action","outcome","message","title","detail") if k in d})'; }

echo "--- read"
api "$I" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("  ", d["status"], "managed" if d["managed"] else "unmanaged", d["config"].get("limits.memory"), "mem", d["state"]["memory_usage"], "cpu ns", d["state"]["cpu_usage_ns"])'
echo "--- stop, start, restart"
for action in stop start restart; do T0=$(date +%s%N); api -X POST -d "{\"action\": \"$action\"}" "$I/state" | show; echo "     $(( ($(date +%s%N) - T0) / 1000000 )) ms"; done
echo "--- config: set and unset"
api -X PATCH -d '{"set": {"limits.memory": "384MiB", "user.note": "set from corral"}}' "$I/config" | show
echo "   incus says: $(incus config get $NAME limits.memory) / $(incus config get $NAME user.note)"
api -X PATCH -d '{"unset": ["user.note"]}' "$I/config" | show
echo "   incus says user.note='$(incus config get $NAME user.note)'"
api -X PATCH -d '{"set": {"user.corral.stack": "x"}}' "$I/config" | show
echo "--- snapshot, change, restore"
api -X POST -d '{"name": "before"}' "$I/snapshots" | show
incus exec "$NAME" -- sh -c 'echo changed > /root/marker'
api -X POST -d '{}' "$I/snapshots/before/restore" | show
api -X POST -d "{\"confirm\": \"$NAME\"}" "$I/snapshots/before/restore" | show
echo "   marker after restore: $(incus exec $NAME -- sh -c 'cat /root/marker 2>/dev/null || echo gone')"
api -X DELETE "$I/snapshots/before" | show
echo "--- console log"
api "$I/console" | python3 -c 'import json,sys; log=json.load(sys.stdin)["log"]; print("  ", len(log), "bytes, last line:", (log.strip().splitlines() or ["(empty)"])[-1][:100])'
echo "--- terminal through corral's websocket"
SESSION=$(awk '$6=="corral_session"{print $7}' "$JAR")
SESSION="$SESSION" ORIGIN="$U" CA="$CA" /opt/corral/venv/bin/python3 - "$U" "$NAME" <<'PY'
import json, os, ssl, sys, time
from websockets.sync.client import connect
base, name = sys.argv[1], sys.argv[2]
ctx = ssl.create_default_context(cafile=os.environ["CA"])
url = base.replace("https://", "wss://") + f"/api/v1/instances/default/{name}/terminal?cols=80&rows=24"
headers = {"Cookie": f"corral_session={os.environ['SESSION']}", "Origin": os.environ["ORIGIN"]}
with connect(url, ssl=ctx, additional_headers=headers, open_timeout=10) as ws:
    ws.send(json.dumps({"cols": 132, "rows": 40}))
    ws.send(b"stty size; echo hola-$((40+2)); exit\r")
    seen, deadline = b"", time.time() + 15
    try:
        while time.time() < deadline:
            seen += ws.recv(timeout=deadline - time.time())
    except Exception as error:
        print("   closed:", type(error).__name__, getattr(error, "rcvd", None))
    text = seen.decode(errors="replace")
    print("   saw '40 132':", "40 132" in text, "| saw 'hola-42':", "hola-42" in text)
try:
    with connect(url, ssl=ctx, additional_headers={**headers, "Origin": "https://evil.example"}) as ws:
        ws.recv(timeout=5)
except Exception as error:
    print("   cross-origin:", getattr(getattr(error, "rcvd", None), "code", type(error).__name__))
PY
echo "--- history"
api "$I/history" | python3 -c 'import json,sys; [print("  ", a["action"], a["outcome"], a["detail"] or "", a["message"] or "") for a in json.load(sys.stdin)["actions"]]'
echo "--- delete: refused without the name, done with it"
api -X POST -d '{}' "$I/delete" | show
api -X POST -d "{\"confirm\": \"$NAME\"}" "$I/delete" | show
incus list -c ns -f csv
