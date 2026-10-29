#!/bin/bash
# PLAN 2 on a lab member, after corral-setup: a stack from lab/stacks/lab-shop.yaml through the
# CLI as the admin (kinit, then SPNEGO), from a refused plan to a running stack, what it left in
# Incus, an empty second plan, and a delete that leaves nothing with the stack's key.
# Run as root on the VM, with the admin's Kerberos password on stdin (never in argv) and the
# manifest at /root/lab-shop.yaml. ADMIN defaults to ana.
set -uo pipefail
IFS= read -r PW
ADMIN=${ADMIN:-ana}
DOMAIN=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["domain"])')
REALM=${DOMAIN^^}
U="https://corral.${DOMAIN}:7443"
CA=/usr/local/share/ca-certificates/corral-ca.crt
MANIFEST=/tmp/lab-shop.yaml
install -m 0644 /root/lab-shop.yaml "$MANIFEST"
as_admin() { runuser -u "$ADMIN" -- env CORRAL_URL="$U" CORRAL_CA_FILE="$CA" corral "$@"; }
now() { date +%s.%N; }
since() { python3 -c "import sys; print(f'{float(sys.argv[2]) - float(sys.argv[1]):.1f} s')" "$1" "$(now)"; }
keyed() {  # every instance and custom volume, in any project, with a user.corral.stack key
    incus query "/1.0/instances?all-projects=true&recursion=1" | python3 -c '
import json, sys
for i in json.load(sys.stdin):
    if "user.corral.stack" in i["config"]:
        print("  instance", i["project"], i["name"], i["status"], i["config"]["user.corral.stack"][:8])'
    for pool in $(incus query /1.0/storage-pools | python3 -c 'import json,sys; [print(p.rsplit("/",1)[1]) for p in json.load(sys.stdin)]'); do
        incus query "/1.0/storage-pools/$pool/volumes?all-projects=true&recursion=1" | python3 -c '
import json, sys
for v in json.load(sys.stdin):
    if "user.corral.stack" in (v.get("config") or {}):
        print("  volume", v["project"], v["name"], v["config"].get("size"), sys.argv[1])' "$pool"
    done
}

printf '%s\n' "$PW" | runuser -u "$ADMIN" -- timeout 20 script -qc "kinit $ADMIN@$REALM" /dev/null >/dev/null
echo "--- where stacks go"
as_admin cluster show | grep -E '"stack_(pool|network)"'
echo "--- validate"
as_admin validate "$MANIFEST"
echo "--- plan before the provided secret is set (must be refused)"
as_admin plan "$MANIFEST"; echo "  exit $?"
echo "--- set the provided secret (stdin)"
printf 'hello from the lab\n' | as_admin secret set lab-shop greeting
echo "--- plan"
PLAN_OUT=$(as_admin plan "$MANIFEST"); echo "$PLAN_OUT"
PLAN_ID=$(echo "$PLAN_OUT" | sed -n 's/^read it, then: corral apply //p')
echo "--- apply $PLAN_ID"
T0=$(now)
as_admin apply "$PLAN_ID"; echo "  exit $?, $(since "$T0")"
echo "--- what Incus holds"
keyed
WEB=$(incus query /1.0/instances/lab-shop-web/state | python3 -c '
import json,sys; s=json.load(sys.stdin)
print(next(a["address"] for a in s["network"]["eth0"]["addresses"] if a["family"] == "inet"))')
echo "  web: $(curl -s "http://$WEB/" | tr '\n' ' ')"
echo "  db:  $(incus exec lab-shop-db -- psql -U postgres -d shop -tAc 'select 42')"
echo "  db password in Incus: $(incus config get lab-shop-db environment.POSTGRES_PASSWORD | tr -d '\n' | wc -c) characters"
echo "  pgdata mounted: $(incus exec lab-shop-db -- sh -c 'test -f /var/lib/postgresql/data/pgdata/PG_VERSION && echo yes')"
echo "  tool: $(incus exec lab-shop-tool -- cat /etc/debian_version)"
echo "--- a second plan must be empty"
as_admin plan "$MANIFEST" | sed -n '/nothing to do/p;/^  [+-]/p'
echo "--- delete"
DEL_OUT=$(as_admin plan --delete lab-shop); echo "$DEL_OUT"
DEL_ID=$(echo "$DEL_OUT" | sed -n 's/^read it, then: corral apply //p')
T0=$(now)
as_admin apply "$DEL_ID"; echo "  exit $?, $(since "$T0")"
echo "--- left with a stack key (must be nothing)"
keyed
as_admin stacks
