#!/usr/bin/env bash
# Browser checks for Material Master against the real back end and a throwaway database.
#
#   frontend/material-master/tests/run.sh
#
# Needs the local PostgreSQL (`make db` in backend/), Node with the `playwright` package and
# its Chromium. Creates the database `goxl_material_ui_test` on localhost, fills it with
# invented companies and drops it at the end. It never uses the development database.
# Screenshots go to $SHOTS when that is set.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
backend="$(cd "$here/../../../backend" && pwd)"
db=goxl_material_ui_test
export PGHOST=localhost PGPORT="${PGPORT_LOCAL:-5433}" PGUSER=postgres
export GOXL_ENVIRONMENT=development
export GOXL_DATABASE_URL="postgresql+psycopg://goxl_app:goxl_app_dev@localhost:$PGPORT/$db"
export GOXL_DATABASE_OWNER_URL="postgresql+psycopg://goxl_owner:goxl_owner_dev@localhost:$PGPORT/$db"
work="$(mktemp -d)"
export GOXL_STORAGE_LOCAL_DIR="$work/storage" SEED="$work/seed.json" TEST_DB="$db"
drop() { psql -q -d postgres -c "DROP DATABASE IF EXISTS $db WITH (FORCE)" 2>/dev/null; }
trap 'drop; rm -rf "$work"' EXIT

drop
cd "$backend"
scripts/create-db.sh "$db" >/dev/null
uv run --quiet alembic upgrade heads >/dev/null
uv run --quiet python -m app.cli sync-registry >/dev/null
PYTHONPATH=. uv run --quiet python -W ignore "$here/seed.py" "$SEED"

node "$here/phase1.js" >"$work/1" 2>&1 & one=$!
node "$here/phase2.js" >"$work/2" 2>&1 & two=$!
result=0
wait $one || result=1
wait $two || result=1
cat "$work/1" "$work/2"
exit $result
