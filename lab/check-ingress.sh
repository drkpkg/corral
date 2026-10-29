#!/bin/bash
# PLAN 4 on a lab member, after corral-setup: the ingress enabled through the CLI, the TLS mode
# stated, examples/stacks/hello.yaml applied with its route, the route asked from this member,
# and both the stack and the ingress deleted again. Run as root on the VM, with the admin's
# Kerberos password on stdin and the example at /root/hello.yaml. ADMIN defaults to ana.
set -uo pipefail
IFS= read -r PW
ADMIN=${ADMIN:-ana}
read_answer() { python3 -c "import json; print(json.load(open('/etc/corral/setup.json'))['answers']['$1'])"; }
DOMAIN=$(read_answer domain); MEMBER=$(read_answer member_name); ADDRESS=$(read_answer member_address)
U="https://corral.${DOMAIN}:7443"
CA=/usr/local/share/ca-certificates/corral-ca.crt
install -m 0644 /root/hello.yaml /tmp/hello.yaml
as_admin() { runuser -u "$ADMIN" -- env CORRAL_URL="$U" CORRAL_CA_FILE="$CA" corral "$@"; }
plan_id() { sed -n 's/^read it, then: corral apply //p'; }
now() { date +%s.%N; }
since() { python3 -c "import sys; print(f'{float(sys.argv[2]) - float(sys.argv[1]):.1f} s')" "$1" "$(now)"; }
printf '%s\n' "$PW" | runuser -u "$ADMIN" -- timeout 20 script -qc "kinit $ADMIN@${DOMAIN^^}" /dev/null >/dev/null

echo "--- a route before the ingress exists (must be refused)"
as_admin plan /tmp/hello.yaml; echo "  exit $?"
echo "--- state the TLS mode"
as_admin cluster settings --ingress-tls internal | grep ingress_tls
echo "--- enable the ingress on $MEMBER"
OUT=$(as_admin ingress enable "$MEMBER"); echo "$OUT"
T0=$(now); as_admin apply "$(echo "$OUT" | plan_id)"; echo "  exit $?, $(since "$T0")"
echo "--- the route"
OUT=$(as_admin plan /tmp/hello.yaml); echo "$OUT"
T0=$(now); as_admin apply "$(echo "$OUT" | plan_id)"; echo "  exit $?, $(since "$T0")"
HOST="hello.${DOMAIN}"
echo "--- from this member, as a LAN client would ask"
curl -s --max-time 5 --cacert <(incus exec ingress-${MEMBER}-caddy -- cat /data/caddy/pki/authorities/local/root.crt) \
    --resolve "$HOST:9443:$ADDRESS" "https://$HOST:9443/" | head -c 120; echo
curl -s --max-time 5 -o /dev/null -w "  http: %{http_code} -> %{redirect_url}\n" --resolve "$HOST:9080:$ADDRESS" "http://$HOST:9080/x?y=1"
echo "--- the route file"
incus exec ingress-${MEMBER}-caddy -- cat "/etc/caddy/route-$HOST.caddyfile"
echo "--- a second plan must be empty"
as_admin plan /tmp/hello.yaml | sed -n '/nothing to do/p;/^  [+-]/p'
echo "--- the ingress cannot go while it serves the route (must be refused)"
as_admin plan --delete "ingress-${MEMBER}"; echo "  exit $?"
echo "--- delete hello, then the ingress"
OUT=$(as_admin plan --delete hello); echo "$OUT"; as_admin apply "$(echo "$OUT" | plan_id)" | tail -1
incus exec ingress-${MEMBER}-caddy -- ls /etc/caddy/
OUT=$(as_admin plan --delete "ingress-${MEMBER}"); as_admin apply "$(echo "$OUT" | plan_id)" | tail -1
as_admin stacks
incus list -c ns -f csv
