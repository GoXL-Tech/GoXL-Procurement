#!/usr/bin/env bash
# Browser checks for Material Master against the real back end and a throwaway database.
#
#   frontend/material-master/tests/run.sh              every phase
#   frontend/material-master/tests/run.sh phase4       only that one
#
# Needs the local PostgreSQL (`make db` in backend/), Node with the `playwright` package and
# its Chromium. Each run makes its own database on localhost, fills it with invented
# companies and deletes that one at the end (see database.sh). Ports are free ones picked per
# suite, so runs side by side do not meet. Screenshots go to $SHOTS when that is set.
#
# SCREEN is the folder of the screen under test. ../../notification-center/tests/run.sh sets
# it to run its own checks with this same kit.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
backend="$(cd "$here/../../../backend" && pwd)"
source "$here/database.sh"
export SCREEN="${SCREEN:-$(dirname "$here")}"

work="$(mktemp -d)"
kids=()
finish() {
  for kid in "${kids[@]}"; do kill "$kid" 2>/dev/null || true; done
  wait || true
  drop_database || true
  rm -rf "$work"
}
trap finish EXIT
trap 'exit 130' INT TERM

make_database "$(new_name)"
export GOXL_ENVIRONMENT=development TEST_DB="$created"
export GOXL_DATABASE_URL="postgresql+psycopg://goxl_app:goxl_app_dev@localhost:$PGPORT/$created"
export GOXL_DATABASE_OWNER_URL="postgresql+psycopg://goxl_owner:goxl_owner_dev@localhost:$PGPORT/$created"
export GOXL_STORAGE_LOCAL_DIR="$work/storage" SEED="$work/seed.json"

cd "$backend"
uv run --quiet alembic upgrade heads >/dev/null
uv run --quiet python -m app.cli sync-registry >/dev/null
PYTHONPATH=. uv run --quiet python -W ignore "$SCREEN/tests/seed.py" "$SEED"

suites=("$@")
[ $# -gt 0 ] || suites=(phase1 phase2 phase3 phase4 phase5)
for suite in "${suites[@]}"; do
  node "$SCREEN/tests/$suite.js" >"$work/$suite" 2>&1 & kids+=($!)
done
result=0
for kid in "${kids[@]}"; do wait "$kid" || result=1; done
kids=()
for suite in "${suites[@]}"; do cat "$work/$suite"; done
exit $result
