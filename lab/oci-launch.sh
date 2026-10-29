#!/bin/sh
# PLAN 0.4: launch an OCI image through the REST API with ?target=, secret in the body.
# Usage: oci-launch.sh <name> <image> ; runs on a member, over the local unix socket.
set -eu
NAME=$1; IMAGE=$2
api() { curl -sS --unix-socket /var/lib/incus/unix.socket "$@"; }
BODY=$(jq -n --arg n "$NAME" --arg img "$IMAGE" '{
  name: $n, type: "container",
  source: {type: "image", protocol: "oci", server: "https://docker.io", alias: $img},
  config: {"limits.memory": "512MiB", "environment.POSTGRES_PASSWORD": "lab-only-not-secret"},
  start: true}')
T0=$(date +%s%N)
OP=$(api -X POST "http://incus/1.0/instances?project=default&target=$(hostname)" -d "$BODY" | jq -r .operation)
api "http://incus${OP}/wait?timeout=600" | jq -c '{status: .metadata.status, err: .metadata.err}'
T1=$(date +%s%N)
echo "launch $NAME: $(( (T1 - T0) / 1000000 )) ms"
