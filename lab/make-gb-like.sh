#!/bin/bash
# Build corral-lab-3 to look like the LAN server before corral (lab/README.md): Incus 7.5.1 as
# a cluster of one on a `dir` pool, a bridge, and hand-built system containers, one of them
# (`edge`) holding 0.0.0.0:80 and :443 through proxy devices, one (`db`) with a host bind mount.
# corral-setup is then run on it, and must leave all of this as it was.
# The inner bridge is 10.43.0.0/24, not the LAN server's 10.42.0.0/24: the VM itself sits on that
# network, and the same subnet inside it cuts its own uplink.
# Usage: lab/make-gb-like.sh [remote]
set -euo pipefail
R=${1:-gb}
P=(--project corral-lab)
cd "$(dirname "$0")"
./rebuild.sh "$R" corral-lab-3
incus file push preseed-bootstrap.yaml "$R:corral-lab-3/root/" "${P[@]}"
incus exec "$R:corral-lab-3" "${P[@]}" -- bash -euc '
mkdir -p /etc/apt/keyrings
curl -fsSL https://pkgs.zabbly.com/key.asc -o /etc/apt/keyrings/zabbly.asc
printf "Types: deb\nURIs: https://pkgs.zabbly.com/incus/stable\nSuites: resolute\nComponents: main\nArchitectures: amd64\nSigned-By: /etc/apt/keyrings/zabbly.asc\n" \
    > /etc/apt/sources.list.d/zabbly-incus-stable.sources
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq incus=1:7.5.1-ubuntu26.04-202610120541 \
    incus-client=1:7.5.1-ubuntu26.04-202610120541 >/dev/null
ADDR=$(ip -4 -o addr show enp5s0 | awk "{print \$4}" | cut -d/ -f1)
cat <<PRESEED | incus admin init --preseed
config:
  core.https_address: "[::]:8443"
  cluster.https_address: "$ADDR:8443"
cluster: {server_name: node01, enabled: true}
storage_pools: [{name: default, driver: dir}]
networks: [{name: incusbr0, type: bridge, config: {ipv4.address: 10.43.0.1/24, ipv4.nat: "true", ipv6.address: none}}]
profiles: [{name: default, devices: {root: {type: disk, path: /, pool: default}, eth0: {type: nic, name: eth0, network: incusbr0}}}]
PRESEED
mkdir -p /srv/backups/postgresql
incus launch images:ubuntu/24.04 db -d root,size=5GiB -c limits.memory=512MiB -q </dev/null
incus config device add db backups disk source=/srv/backups/postgresql path=/var/backups/postgresql >/dev/null
incus launch images:ubuntu/24.04 edge -d root,size=2GiB -c limits.memory=256MiB -q </dev/null
incus config device override edge eth0 ipv4.address=10.43.0.10 >/dev/null
incus config device add edge http proxy listen=tcp:0.0.0.0:80 connect=tcp:10.43.0.10:80 nat=true >/dev/null
incus config device add edge https proxy listen=tcp:0.0.0.0:443 connect=tcp:10.43.0.10:443 nat=true >/dev/null
incus list -f csv -c ns4; incus storage list -f csv
'
