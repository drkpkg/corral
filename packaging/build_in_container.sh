#!/usr/bin/env bash
# Builds corral's .deb inside ubuntu:26.04 (see build_deb.sh). Mounts: /src (repo, read-only),
# /out (dist/), /cache (the pinned CPython tarball and restic).
#
# The payload is assembled at its installed path (/opt/corral), because pip writes absolute
# paths into console-script shebangs, and then copied into the staging tree.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
VERSION="${CORRAL_DEB_VERSION:?}"
ROOT=/opt/corral
STAGE=$(mktemp -d /tmp/corral-stage.XXXXXX)

say() { printf '  %s\n' "$1"; }

say "build dependencies"
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential libkrb5-dev ca-certificates \
    dpkg-dev zstd >/dev/null

say "CPython ${CORRAL_PYTHON_TARBALL}"
rm -rf "$ROOT" /tmp/python
tar -xzf "/cache/${CORRAL_PYTHON_TARBALL}" -C /tmp
mkdir -p "$ROOT"
mv /tmp/python "$ROOT/venv"
PY="$ROOT/venv/bin/python3"
"$PY" -m pip install --quiet --upgrade pip

say "backend requirements (gssapi builds against this image's krb5)"
# python-build-standalone's sysconfig names clang; this image has gcc.
CC=gcc LDSHARED="gcc -pthread -shared" \
    "$PY" -m pip install --quiet --retries 5 -r /src/backend/requirements.txt
say "restic (ADR 0020)"
install -m 0755 /cache/restic "$ROOT/venv/bin/restic"
"$ROOT/venv/bin/restic" version
say "the CLI"
mkdir -p /tmp/cli
tar -C /src/cli --exclude=./.venv --exclude='*.egg-info' --exclude=./build -cf - . \
    | tar -C /tmp/cli -xf -
"$PY" -m pip install --quiet --no-deps /tmp/cli
"$PY" -m pip check

# Source without what must never travel in a package: tests, venvs, caches, coverage, .env.
copy_source() {
    mkdir -p "$2"
    tar -C "$1" --exclude=./.venv --exclude=./tests --exclude='__pycache__' --exclude='*.pyc' \
        --exclude=./.pytest_cache --exclude=./htmlcov --exclude=./.coverage --exclude=./.env \
        --exclude='*.egg-info' -cf - . | tar -C "$2" -xf -
}
say "sources"
copy_source /src/backend "$ROOT/backend"
copy_source /src/setup "$ROOT/setup"
mkdir -p "$ROOT/schema" "$ROOT/frontend/dist"
cp /src/schema/*.json "$ROOT/schema/"     # the manifest schema (ADR 0004), read at runtime
cp -r /out/panel/browser "$ROOT/frontend/dist/browser"   # built by build_frontend_in_container.sh
for must in backend/wsgi.py backend/worker.py backend/gunicorn_conf.py \
            backend/migrations/env.py schema/stack.v1.json frontend/dist/browser/index.html \
            setup/corral_setup/main.py; do
    [ -f "$ROOT/$must" ] || { echo "ERROR: $must is missing from the payload" >&2; exit 1; }
done
if find "$ROOT/backend" "$ROOT/setup" -name 'test_*.py' | grep -q .; then
    echo "ERROR: tests leaked into the payload" >&2; exit 1
fi

mkdir -p "$STAGE/opt" "$STAGE/usr/sbin" "$STAGE/usr/bin" "$STAGE/usr/lib/systemd/system" \
    "$STAGE/DEBIAN" "$STAGE/usr/share/doc/corral"
cp -a "$ROOT" "$STAGE/opt/"
install -m 0755 /src/packaging/bin/corral-manage "$STAGE/usr/sbin/corral-manage"
cat > "$STAGE/usr/sbin/corral-setup" <<'WRAPPER'
#!/bin/sh
# corral's installer (ADR 0010). It runs on corral's bundled interpreter.
export PYTHONPATH=/opt/corral/setup
exec /opt/corral/venv/bin/python3 -m corral_setup.main "$@"
WRAPPER
chmod 0755 "$STAGE/usr/sbin/corral-setup"
ln -s /opt/corral/venv/bin/corral "$STAGE/usr/bin/corral"
cp /src/packaging/deb/corral/systemd/*.service "$STAGE/usr/lib/systemd/system/"
install -m 0644 /src/corral.env.example "$STAGE/usr/share/doc/corral/corral.env.example"
for script in postinst prerm postrm; do
    install -m 0755 "/src/packaging/deb/corral/$script" "$STAGE/DEBIAN/$script"
done
SIZE=$(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)
sed -e "s|@VERSION@|${VERSION}|" -e "s|@MAINTAINER@|corral <corral@localhost>|" \
    -e "s|@INSTALLED_SIZE@|${SIZE}|" /src/packaging/deb/corral/control.in > "$STAGE/DEBIAN/control"

DEB="/out/corral_${VERSION}_amd64.deb"
rm -f /out/corral_*.deb
dpkg-deb --build --root-owner-group -Zzstd -z9 "$STAGE" "$DEB.part" >/dev/null
mv "$DEB.part" "$DEB"
chown "${HOST_UID}:${HOST_GID}" "$DEB"
dpkg-deb --info "$DEB" | sed -n '/Package/,/Installed-Size/p'
ls -lh "$DEB"
