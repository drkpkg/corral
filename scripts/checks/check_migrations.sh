#!/usr/bin/env bash
# Replay every migration onto a scratch database, then compare the result with the models
# (backend/scripts/check_schema_drift.py). Scratch, never the dev database: this drops what it
# creates. Needs the development PostgreSQL (make dev-up).
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT=$(pwd)
DB=corral_migration_replay
psql_dev() { docker compose -f "$ROOT/compose.dev.yaml" exec -T postgres psql -U corral -d postgres -qc "$1" >/dev/null; }
cleanup() { psql_dev "DROP DATABASE IF EXISTS ${DB};" || true; }
trap cleanup EXIT
cleanup
psql_dev "CREATE DATABASE ${DB};"
export CORRAL_ENV=testing
export CORRAL_DATABASE_URL="postgresql://corral:corral-dev-only@127.0.0.1:55432/${DB}"
cd backend
log=$(mktemp)
if ! FLASK_APP=wsgi.py .venv/bin/flask db upgrade >"$log" 2>&1; then
  echo "check-migrations: the migration chain does not apply from nothing:"
  tail -20 "$log"
  exit 1
fi
echo "check-migrations: $(grep -c 'Running upgrade' "$log" || true) migration(s) applied"
.venv/bin/python scripts/check_schema_drift.py
