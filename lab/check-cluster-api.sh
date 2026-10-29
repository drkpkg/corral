#!/bin/bash
# After corral-setup on a lab VM, through the panel's API as the admin (PLAN 1.4): the inventory
# shows the hand-built instances as unmanaged, pools show booked against real capacity, and the
# stack pool grows by $GROW (default 2GiB) with the session's CSRF token. Then a shrink is refused.
# Run as root on the VM, with the admin's Kerberos password in $PW.
set -uo pipefail
: "${PW:?set PW}"
ADMIN=${ADMIN:-ana}
GROW_BY=${GROW:-2}
DOMAIN=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["domain"])')
POOL=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["pool"]["name"])')
MEMBER=$(python3 -c 'import json; print(json.load(open("/etc/corral/setup.json"))["answers"]["member_name"])')
U="https://corral.${DOMAIN}:7443"
CA=/usr/local/share/ca-certificates/corral-ca.crt
JAR=$(mktemp)

CSRF=$(curl -s --cacert "$CA" -c "$JAR" -H "Origin: $U" -H "Content-Type: application/json" \
    --data-binary @- "$U/api/v1/auth/login" <<EOF | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])'
{"username": "$ADMIN", "password": "$PW"}
EOF
)
api() { curl -s --cacert "$CA" -b "$JAR" -H "Origin: $U" -H "X-CSRF-Token: $CSRF" "$@"; }

echo "--- inventory"
api "$U/api/v1/cluster/inventory" | python3 -c 'import json,sys
for i in json.load(sys.stdin)["instances"]:
    print("  %-12s %-8s %s" % (i["name"], i["status"], "managed" if i["managed"] else "unmanaged"))'

echo "--- pools"
show_pools() {
    api "$U/api/v1/cluster/pools" | python3 -c 'import json,sys
for p in json.load(sys.stdin)["pools"]:
    keys = ("size", "total", "used", "booked", "free", "quota_enforced")
    print("  %-8s %-5s " % (p["pool"], p["kind"]) + " ".join("%s=%s" % (k, p[k]) for k in keys))'
}
show_pools

echo "--- grow $POOL by ${GROW_BY}GiB"
CURRENT=$(incus storage get "$POOL" size --target "$MEMBER")
NEW="$(( ${CURRENT%GiB} + GROW_BY ))GiB"
api -X POST -H "Content-Type: application/json" -d "{\"size\": \"$NEW\"}" \
    "$U/api/v1/cluster/pools/$POOL/members/$MEMBER/grow"; echo
echo "  incus says: $(incus storage get "$POOL" size --target "$MEMBER")"
echo "--- shrink back to $CURRENT (must be refused)"
api -X POST -H "Content-Type: application/json" -d "{\"size\": \"$CURRENT\"}" \
    "$U/api/v1/cluster/pools/$POOL/members/$MEMBER/grow" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(" ", d["status"], d["title"])'
echo "--- grow without the CSRF token (must be refused)"
curl -s -o /dev/null -w "  %{http_code}\n" --cacert "$CA" -b "$JAR" -H "Origin: $U" \
    -H "Content-Type: application/json" -d '{"size": "999GiB"}' \
    "$U/api/v1/cluster/pools/$POOL/members/$MEMBER/grow"
