#!/bin/bash
# Rebuild the phase 0 / phase 1 lab from nothing: two plain Ubuntu 26.04 VMs, each with an empty
# 30 GiB block device (/dev/sdb inside) for a btrfs pool on a real disk. Nothing is installed in
# them, so `corral setup` can be tested on a bare host.
#
# Usage: lab/rebuild.sh [remote] [vm...]   (default: gb, both VMs)
# Everything lives in the project `corral-lab`; deleting that project removes the lab.
set -euo pipefail
R=${1:-gb}
shift || true
VMS=("${@:-corral-lab-1 corral-lab-2}")
read -r -a VMS <<<"${VMS[*]}"
P=(--project corral-lab)
IMAGE=images:ubuntu/26.04   # not /cloud: build 20261012_07:42 of the cloud image reboot-looped

if incus project show "$R:corral-lab" >/dev/null 2>&1; then
  for vm in "${VMS[@]}"; do
    incus delete -f "$R:$vm" "${P[@]}" 2>/dev/null || true
    incus storage volume delete "$R:default" "$vm-disk" "${P[@]}" 2>/dev/null || true
  done
else
  incus project create "$R:corral-lab" -c features.profiles=false -c features.images=false \
    -c features.networks=false -c features.storage.volumes=true
  incus project set "$R:corral-lab" user.purpose="corral lab; safe to delete"
fi

make_vm() {  # name cpu memory root_size
  # </dev/null: these read YAML from a stdin that is not a terminal and wait for its end.
  incus storage volume create "$R:default" "$1-disk" --type=block size=30GiB "${P[@]}" </dev/null
  incus init "$IMAGE" "$R:$1" --vm "${P[@]}" -c limits.cpu="$2" -c limits.memory="$3" \
    -d root,size="$4" -c user.purpose="corral lab" </dev/null
  incus storage volume attach "$R:default" "$1-disk" "$1" "${P[@]}"
  incus start "$R:$1" "${P[@]}"
}
declare -A SPEC=([corral-lab-1]="4 8GiB 40GiB" [corral-lab-2]="2 4GiB 20GiB"
                 [corral-lab-3]="2 4GiB 30GiB")
for vm in "${VMS[@]}"; do
  read -r cpu memory root <<<"${SPEC[$vm]:?unknown lab VM $vm}"
  make_vm "$vm" "$cpu" "$memory" "$root"
done

for vm in "${VMS[@]}"; do
  for _ in $(seq 1 60); do incus exec "$R:$vm" "${P[@]}" -- true 2>/dev/null && break; sleep 3; done
  incus exec "$R:$vm" "${P[@]}" -- sh -c \
    '. /etc/os-release; echo "$(hostname): $PRETTY_NAME, $(uname -r), $(ip -4 -o addr show enp5s0 | awk "{print \$4}"), incus: $(command -v incus || echo none)"'
done
