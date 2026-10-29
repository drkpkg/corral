#!/usr/bin/env bash
# Builds the panel inside node:24-bookworm-slim (see build_deb.sh), from the lockfile, so the
# .deb never ships what happened to be in this workstation's node_modules. Mounts: /src
# (frontend/, read-only) and /out (dist/panel). The members never get Node.
set -euo pipefail
mkdir -p /work
tar -C /src --exclude=./node_modules --exclude=./dist --exclude=./.angular --exclude=./out-tsc \
    -cf - . | tar -C /work -xf -
cd /work
npm ci --no-audit --no-fund --loglevel=error
node scripts/generate-types.mjs --check
npx ng build --configuration production >/dev/null
rm -rf /out/browser
cp -r dist/browser /out/browser
chown -R "${HOST_UID}:${HOST_GID}" /out
echo "  panel: $(du -sh /out/browser | cut -f1)"
