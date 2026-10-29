#!/bin/bash
# After corral-setup on a lab VM: does each way in work? Run as root on the VM, with the admin's
# Kerberos password in $PW and the admin's user name in $ADMIN (default ana).
#   1. the panel's form (curl), then a protected read with the session cookie;
#   2. kinit as the admin user, then the CLI over Negotiate;
#   3. pam_krb5: the admin authenticates to the host with the Kerberos password.
set -uo pipefail
: "${PW:?set PW}"
ADMIN=${ADMIN:-ana}
DOMAIN=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["domain"])')
REALM=${DOMAIN^^}
U="https://corral.${DOMAIN}:7443"
CA=/usr/local/share/ca-certificates/corral-ca.crt
JAR=$(mktemp)

echo "--- 1. panel form"
curl -s --cacert "$CA" -c "$JAR" -H "Origin: $U" -H "Content-Type: application/json" \
    --data-binary @- "$U/api/v1/auth/login" <<EOF | python3 -c 'import json,sys; d=json.load(sys.stdin); print({k: d.get(k) for k in ("principal", "role", "title")})'
{"username": "$ADMIN", "password": "$PW"}
EOF
curl -s --cacert "$CA" -b "$JAR" "$U/api/v1/cluster/members" \
    | python3 -c 'import json,sys; d=json.load(sys.stdin); print("members:", [m["name"] for m in d["members"]], "quorum:", d["quorum"]["status"])'

echo "--- 2. kinit + CLI as $ADMIN"
printf '%s\n' "$PW" | runuser -u "$ADMIN" -- timeout 20 script -qc "kinit $ADMIN@$REALM" /dev/null >/dev/null
runuser -u "$ADMIN" -- klist | sed -n 2p
runuser -u "$ADMIN" -- env CORRAL_URL="$U" CORRAL_CA_FILE="$CA" corral whoami
runuser -u "$ADMIN" -- env CORRAL_URL="$U" CORRAL_CA_FILE="$CA" corral cluster pools \
    | python3 -c 'import json,sys; [print(" ", p["pool"], p["kind"], "total", p["total"], "booked", p["booked"]) for p in json.load(sys.stdin)["pools"]]'

echo "--- 3. pam_krb5"
command -v pamtester >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq pamtester >/dev/null
# pamtester flushes typed-ahead input before it prompts, so answer the prompt through a pty.
pam_try() {
    PAM_PASSWORD="$1" python3 - "$ADMIN" <<'PY'
import os, pty, sys, time
pid, fd = pty.fork()
if pid == 0:
    os.execvp("pamtester", ["pamtester", "login", sys.argv[1], "authenticate"])
seen, deadline = b"", time.time() + 20
while b"assword" not in seen and time.time() < deadline:
    seen += os.read(fd, 1024)
os.write(fd, os.environ["PAM_PASSWORD"].encode() + b"\n")
out = b""
while True:
    try:
        chunk = os.read(fd, 1024)
    except OSError:
        break
    if not chunk:
        break
    out += chunk
os.waitpid(pid, 0)
print("  " + out.decode(errors="replace").strip().splitlines()[-1])
PY
}
pam_try "$PW"
pam_try "wrong-password"
