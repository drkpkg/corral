#!/bin/bash
# PLAN 0.7: can a new process find an Incus operation, and its result, after the waiting
# client disconnected? How long is a finished operation kept?
set -eu
api() { curl -sS --unix-socket /var/lib/incus/unix.socket "$@"; }
IMAGE=${1:-library/redis:7}; NAME=${2:-op1}
BODY=$(jq -n --arg n "$NAME" --arg img "$IMAGE" '{name: $n, type: "container",
  source: {type: "image", protocol: "oci", server: "https://docker.io", alias: $img}, start: true}')
OP=$(api -X POST "http://incus/1.0/instances?project=default" -d "$BODY" | jq -r .operation)
echo "operation $OP"
timeout 2 curl -sS --unix-socket /var/lib/incus/unix.socket "http://incus${OP}/wait?timeout=600" >/dev/null 2>&1 || echo "waiter killed after 2s"
echo "new process sees: $(api "http://incus${OP}" | jq -c '{status: .metadata.status, class: .metadata.class, resources: .metadata.resources.instances}')"
echo "listed in /1.0/operations: $(api "http://incus/1.0/operations?recursion=1&project=default" | jq -c "[.metadata[][]? | select(.id == \"${OP##*/}\") | .status]")"
RES=$(api "http://incus${OP}/wait?timeout=600" | jq -c '{status: .metadata.status, err: .metadata.err}')
DONE=$(date +%s); echo "second waiter got: $RES"
for t in 1 3 5 8 15 30 60; do
  while [ $(( $(date +%s) - DONE )) -lt $t ]; do sleep 0.2; done
  echo "t+${t}s: $(api "http://incus${OP}" | jq -c '{code: .error_code, status: .metadata.status}')"
done
