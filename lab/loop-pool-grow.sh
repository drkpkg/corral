#!/bin/bash
# Loop-backed btrfs pool with a chosen size, grown online through the REST API while an instance
# writes to it; then a shrink attempt. Runs on a clustered member.
set -euo pipefail
api() { curl -sS --unix-socket /var/lib/incus/unix.socket "$@"; }
wait_op() { api "http://incus$1/wait?timeout=120" | jq -c '{status: .metadata.status, err: .metadata.err}'; }
M=$(hostname)
echo "== create pending on $M, then cluster-wide"
[ "${SKIP_CREATE:-}" ] || api -X POST "http://incus/1.0/storage-pools?target=$M" -d '{"name":"corral","driver":"btrfs","config":{"size":"10GiB"}}' | jq -c '{status, error}'
[ "${SKIP_CREATE:-}" ] || api -X POST "http://incus/1.0/storage-pools" -d '{"name":"corral","driver":"btrfs"}' | jq -c '{status, error}'
api "http://incus/1.0/storage-pools/corral?target=$M" | jq -c '.metadata | {status, config}'
ls -ls /var/lib/incus/disks/
echo "== resources: $(api "http://incus/1.0/storage-pools/corral/resources?target=$M" | jq -c .metadata.space)"
timeout 120 incus launch "${IMAGE:-images:debian/13}" grow1 -s corral -q
for i in $(seq 1 50); do incus exec grow1 -- true 2>/dev/null && break; sleep 0.2; done
incus exec grow1 -- sh -c 'nohup sh -c "i=0; while :; do head -c 1048576 /dev/urandom > /root/f.\$((i%200)); i=\$((i+1)); date +%s >> /root/ticks; sleep 0.2; done" >/dev/null 2>&1 &'
sleep 3
echo "== grow 10GiB -> 20GiB online"
T0=$(date +%s%N)
api -X PATCH "http://incus/1.0/storage-pools/corral?target=$M" -d '{"config":{"size":"20GiB"}}' | jq -c '{status, error}'
echo "patch took $(( ($(date +%s%N)-T0)/1000000 )) ms"
echo "== resources: $(api "http://incus/1.0/storage-pools/corral/resources?target=$M" | jq -c .metadata.space)"
btrfs filesystem show /var/lib/incus/storage-pools/corral | grep -E 'size|devid'
ls -ls /var/lib/incus/disks/
sleep 3
incus exec grow1 -- awk 'NR>1 && $1-p>1 {g++} {p=$1; n++} END {print "ticks", n, "gaps>1s", g+0}' /root/ticks
echo "== shrink 20GiB -> 15GiB"
api -X PATCH "http://incus/1.0/storage-pools/corral?target=$M" -d '{"config":{"size":"15GiB"}}' | jq -c '{status, error}'
echo "== grow without target (member-specific key)"
api -X PATCH "http://incus/1.0/storage-pools/corral" -d '{"config":{"size":"25GiB"}}' | jq -c '{status, error}'
echo "== host fs free: $(df -B1 --output=avail /var/lib/incus | tail -1)  loop file apparent vs allocated:"; du -b --apparent-size /var/lib/incus/disks/corral.img; du -B1 /var/lib/incus/disks/corral.img
