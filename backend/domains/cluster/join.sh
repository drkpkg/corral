#!/bin/sh
# corral-join.sh: makes this server a new member of the cluster corral manages (ADR 0001).
#
# corral's panel shows the command that downloads this file, checks its sha256 and runs it:
#   sudo sh corral-join.sh --name <member> --address <ip> --incus <version> \
#       [--set <entity>/<name>/<key>=<value>]...
# The join token is a secret, so it never goes in argv: it is read from the terminal, or from
# stdin when stdin is not a terminal. It reaches `incus admin init` on stdin, from a builtin.
#
# Every refusal comes before the first change (ADR 0010: setup never destroys). It refuses a host
# that is not Ubuntu 26.04, an address this host does not have, a token for another member, an
# Incus at another version or one that holds anything (joining erases it), and a disk with
# partitions or a filesystem. Then it installs Incus at the cluster's version when it is absent,
# and joins from a preseed.
set -eu

ZABBLY_KEY_URL=https://pkgs.zabbly.com/key.asc
ZABBLY_KEY_FINGERPRINT=4EFC590696CB15B87C73A3AD82CC8797C838DCFD
INCUS_PORT=8443

die() { echo "corral-join: $*" >&2; exit 1; }
say() { echo "corral-join: $*" >&2; }

name='' address='' incus_version='' settings=''
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || die "$1 needs a value"
  case $1 in
    --name) name=$2 ;;
    --address) address=$2 ;;
    --incus) incus_version=$2 ;;
    --set) settings="$settings
$2" ;;
    *) die "unknown argument: $1" ;;
  esac
  shift 2
done
[ -n "$name" ] && [ -n "$address" ] && [ -n "$incus_version" ] ||
  die "usage: corral-join.sh --name <member> --address <ip> --incus <version> [--set e/n/k=v]..."
case $name in ''|-*|*-|*[!A-Za-z0-9-]*) die "invalid member name: $name" ;; esac
case $incus_version in ''|*[!0-9.]*) die "invalid Incus version: $incus_version" ;; esac

# -- checks: nothing changes until they all pass ------------------------------------------------

[ "$(id -u)" -eq 0 ] || die "run it as root (sudo)"
. /etc/os-release
[ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = 26.04 ] ||
  die "this needs Ubuntu 26.04, and this host runs ${PRETTY_NAME:-something else}"
ip -o addr show | awk '{ sub("/.*", "", $4); print $4 }' | grep -qxF "$address" ||
  die "$address is not an address of this host"
case $address in
  *:*) server_address="[$address]:$INCUS_PORT" ;;
  *) server_address="$address:$INCUS_PORT" ;;
esac

member_config=''
old_ifs=$IFS
IFS='
'
for setting in $settings; do
  path=${setting%%=*}
  value=${setting#*=}
  entity=${path%%/*}
  rest=${path#*/}
  object=${rest%%/*}
  key=${rest#*/}
  [ "$path" != "$setting" ] && [ "$rest" != "$path" ] && [ "$key" != "$rest" ] ||
    die "--set $setting: expected <entity>/<name>/<key>=<value>"
  case $entity in storage-pool|network) ;; *) die "--set $setting: unknown entity $entity" ;; esac
  case "$object/$key" in /*|*/|*/*/*|*[!A-Za-z0-9._/-]*) die "--set $setting: invalid name or key" ;; esac
  case $value in *[\"\\]*) die "--set $setting: quotes and backslashes are not allowed" ;; esac
  if [ "$key" = source ] && [ -b "$value" ]; then
    [ "$(lsblk -n -o NAME "$value" | wc -l)" -eq 1 ] ||
      die "$value has partitions; corral never formats a disk that holds anything"
    if blkid -p "$value" >/dev/null 2>&1; then
      die "$value holds a filesystem or a signature; corral never formats a disk that holds anything"
    fi
  fi
  member_config="$member_config
  - entity: $entity
    name: $object
    key: $key
    value: \"$value\""
done
IFS=$old_ifs

if command -v incus >/dev/null 2>&1; then
  installed=$(dpkg-query -W -f '${Version}' incus 2>/dev/null || true)
  case $installed in
    "1:$incus_version-"*) ;;
    *) die "Incus ${installed:-of unknown origin} is installed here, and the cluster runs" \
           "$incus_version; every member runs the same version (ADR 0001)" ;;
  esac
  incus admin waitready --timeout 60 </dev/null || die "the Incus on this host does not answer"
  [ -z "$(incus list --all-projects -f csv -c n </dev/null)" ] ||
    die "this Incus has instances, and joining a cluster erases them"
  [ -z "$(incus storage list -f csv </dev/null)" ] ||
    die "this Incus has storage pools, and joining a cluster erases them"
  [ -z "$(incus network list -f csv </dev/null | awk -F, '$3 == "YES"')" ] ||
    die "this Incus has managed networks, and joining a cluster replaces them"
fi

if [ -t 0 ]; then
  trap 'stty echo 2>/dev/null || true' EXIT INT TERM
  printf 'Join token for %s (from corral'"'"'s panel): ' "$name" >&2
  stty -echo
  read -r token || token=''
  stty echo
  echo >&2
else
  read -r token || true
fi
case ${token:-} in ''|*[!A-Za-z0-9+/=]*) die "that is not a join token" ;; esac
payload=$(printf '%s' "$token" | base64 -d 2>/dev/null) || die "that is not a join token"
case $payload in
  *"\"server_name\":\"$name\""*) ;;
  *) die "that token is for another member; create one for $name in corral's panel" ;;
esac

# -- changes --------------------------------------------------------------------------------------

if ! command -v incus >/dev/null 2>&1; then
  say "installing Incus $incus_version from the Zabbly repository"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends ca-certificates curl gpg >/dev/null
  key=$(curl --proto '=https' -fsSL "$ZABBLY_KEY_URL")
  printf '%s\n' "$key" | gpg --show-keys --with-colons 2>/dev/null |
    grep -q "^fpr:::::::::$ZABBLY_KEY_FINGERPRINT:" ||
    die "the Zabbly key's fingerprint is not $ZABBLY_KEY_FINGERPRINT"
  mkdir -p /etc/apt/keyrings
  printf '%s\n' "$key" >/etc/apt/keyrings/zabbly.asc
  cat >/etc/apt/sources.list.d/zabbly-incus-stable.sources <<EOF
Enabled: yes
Types: deb
URIs: https://pkgs.zabbly.com/incus/stable
Suites: $VERSION_CODENAME
Components: main
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/zabbly.asc
EOF
  apt-get update -qq
  package=$(apt-cache madison incus | awk -v v="1:$incus_version-" 'index($3, v) == 1 { print $3; exit }')
  if [ -z "$package" ]; then
    offered=$(apt-cache madison incus | awk '$3 ~ /^1:/ { sub(/^1:/, "", $3); sub(/-.*/, "", $3); print $3 }' |
      sort -uV | paste -sd ' ' -)
    die "the Zabbly repository no longer has Incus $incus_version (it has: ${offered:-none}), and" \
        "every member runs the same version (ADR 0001). Nothing joined. Upgrade the cluster first:" \
        "on each member, 'sudo apt-get update && sudo apt-get install --only-upgrade incus" \
        "incus-client'. When every member is online again, create a new join in corral's panel."
  fi
  apt-get install -y -qq --no-install-recommends "incus=$package" "incus-client=$package" \
    btrfs-progs >/dev/null
  incus admin waitready --timeout 60 </dev/null
fi

say "joining the cluster as $name ($server_address)"
printf 'config:\n  core.https_address: "%s"\ncluster:\n  enabled: true\n  server_name: "%s"\n  server_address: "%s"\n  cluster_token: "%s"\n  member_config:%s\n' \
  "$server_address" "$name" "$server_address" "$token" "${member_config:- []}" |
  incus admin init --preseed
say "$name joined; corral's panel shows it once it is online"
