#!/usr/bin/env bash
# The pinned, checksummed restic (ADR 0020), as an executable at the path given.
# build_deb.sh puts it in the package and `make install` in the development virtualenv.
set -euo pipefail
TARGET="${1:?usage: fetch_restic.sh <path>}"
cd "$(dirname "$0")/.."

RESTIC_VERSION="0.20.0"
RESTIC_SHA256="0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7"
RESTIC_FILE="restic_${RESTIC_VERSION}_linux_amd64.bz2"

CACHE=dist/cache
mkdir -p "$CACHE"
if ! echo "${RESTIC_SHA256}  ${CACHE}/${RESTIC_FILE}" | sha256sum -c --status 2>/dev/null; then
    echo "downloading restic ${RESTIC_VERSION}"
    curl -fsSL --retry 3 -o "${CACHE}/${RESTIC_FILE}.part" \
        "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/${RESTIC_FILE}"
    mv "${CACHE}/${RESTIC_FILE}.part" "${CACHE}/${RESTIC_FILE}"
fi
echo "${RESTIC_SHA256}  ${CACHE}/${RESTIC_FILE}" | sha256sum -c -
bunzip2 -c "${CACHE}/${RESTIC_FILE}" > "${TARGET}.part"
chmod 0755 "${TARGET}.part"
mv "${TARGET}.part" "$TARGET"
