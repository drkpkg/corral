#!/usr/bin/env bash
# Build corral's .deb for Ubuntu 26.04 into dist/. The host needs docker, curl and sha256sum,
# never dpkg: everything else runs in an ubuntu:26.04 container (packaging/build_in_container.sh),
# which is also what makes gssapi build against the target's MIT krb5.
#
# The interpreter is a pinned, checksummed python-build-standalone CPython 3.11 (ADR 0003), the
# same build OSaaS ships, so what runs corral is never "whatever the URL serves today".
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON_VERSION="3.11.16"
PYTHON_BUILD="20260901"
PYTHON_SHA256="faa0758583a63f14c5eee516af82738403b59c13edda6fc0a21d953febd89eed"
PYTHON_TARBALL="cpython-${PYTHON_VERSION}-linux-x86_64.tar.gz"
PYTHON_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PYTHON_BUILD}/cpython-${PYTHON_VERSION}%2B${PYTHON_BUILD}-x86_64-unknown-linux-gnu-install_only.tar.gz"

CACHE=dist/cache
mkdir -p "$CACHE" dist
if ! echo "${PYTHON_SHA256}  ${CACHE}/${PYTHON_TARBALL}" | sha256sum -c --status 2>/dev/null; then
    echo "downloading CPython ${PYTHON_VERSION} (${PYTHON_BUILD})"
    curl -fsSL --retry 3 -o "${CACHE}/${PYTHON_TARBALL}.part" "$PYTHON_URL"
    mv "${CACHE}/${PYTHON_TARBALL}.part" "${CACHE}/${PYTHON_TARBALL}"
fi
echo "${PYTHON_SHA256}  ${CACHE}/${PYTHON_TARBALL}" | sha256sum -c -

BASE_VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' backend/version.py)
# r<commits> keeps every build newer than the one before it: dpkg compares the hash as text, and
# g27f9... once looked newer than g0b4c... ("downgrading corral" on the LAN server). The `r` sorts
# after the `g` of the builds that came before this scheme.
DEB_VERSION="${BASE_VERSION/.dev/~dev}+r$(git rev-list --count HEAD).g$(git rev-parse --short=10 HEAD)"
if [ -n "$(git status --porcelain)" ]; then
    DEB_VERSION="${DEB_VERSION}.dirty"
fi

packaging/fetch_restic.sh "${CACHE}/restic"

NODE_IMAGE="node:24-bookworm-slim"
echo "building the panel in ${NODE_IMAGE}"
mkdir -p dist/panel
docker volume create corral-build-npm >/dev/null
# The schema is mounted at /schema: the type check reads ../../schema from /work/scripts.
docker run --rm \
    -v "$PWD/frontend:/src:ro" -v "$PWD/schema:/schema:ro" -v "$PWD/dist/panel:/out" \
    -v "$PWD/packaging/build_frontend_in_container.sh:/build.sh:ro" \
    -v corral-build-npm:/root/.npm \
    -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
    "$NODE_IMAGE" bash /build.sh
[ -f dist/panel/browser/index.html ] || { echo "ERROR: the panel did not build" >&2; exit 1; }

docker volume create corral-build-pip >/dev/null
docker run --rm \
    -v "$PWD:/src:ro" -v "$PWD/dist:/out" -v "$PWD/${CACHE}:/cache:ro" \
    -v corral-build-pip:/root/.cache/pip \
    -e CORRAL_DEB_VERSION="$DEB_VERSION" -e CORRAL_PYTHON_TARBALL="$PYTHON_TARBALL" \
    -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
    ubuntu:26.04 bash /src/packaging/build_in_container.sh
