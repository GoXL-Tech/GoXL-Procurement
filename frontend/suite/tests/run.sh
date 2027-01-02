#!/usr/bin/env bash
# Browser checks for the whole app against the real back end and a throwaway database.
#
#   frontend/suite/tests/run.sh              every phase
#   frontend/suite/tests/run.sh journey       only that one
#
# Needs the local PostgreSQL (`make db` in backend/), Node with the `playwright` package and
# its Chromium. Each run makes its own database on localhost, fills it with invented
# companies and deletes that one at the end (see material-master/tests/database.sh). Ports are free ones picked per
# suite, so runs side by side do not meet. Screenshots go to $SHOTS when that is set.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
backend="$(cd "$here/../../../backend" && pwd)"
source "$here/../../material-master/tests/database.sh"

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
export GOXL_SECRET_KEY="only-for-this-throwaway-browser-run-$created"

cd "$backend"
uv run --quiet alembic upgrade heads >/dev/null
uv run --quiet python -m app.cli sync-registry >/dev/null
PYTHONPATH=. uv run --quiet python -W ignore "$here/seed.py" "$SEED"

suites=("$@")
[ $# -gt 0 ] || suites=(rules walk journey together preview cost site recovery reconcile)
for suite in "${suites[@]}"; do
  node "$here/$suite.js" >"$work/$suite" 2>&1 & kids+=($!)
done
result=0
for kid in "${kids[@]}"; do wait "$kid" || result=1; done
kids=()
for suite in "${suites[@]}"; do cat "$work/$suite"; done
exit $result
