#!/usr/bin/env bash
# Checks the promise in database.sh: a run deletes its own database and nothing else.
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/database.sh"
failed=0
check() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; failed=1; fi; }
exists() { [ "$(psql -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = '$1'")" = 1 ]; }

mine="$(new_name)"
other="$(new_name)"
check "two runs never get the same name" '[ "$mine" != "$other" ]'

make_database "$other"
theirs="$created"
created=""                       # from here on it stands for somebody else's database
trap 'created="$theirs"; drop_database' EXIT

check "a name that is taken is refused" '! make_database "$other" 2>/dev/null'
check "after a refusal there is nothing to clean up" '[ -z "$created" ]'
drop_database
check "the database that was there before is still there" 'exists "$other"'

make_database "$mine"
check "a new database is really made" 'exists "$mine"'
drop_database
check "a run deletes its own database" '! exists "$mine"'
check "and leaves the other one alone" 'exists "$other"'
check "a name outside the test pattern is refused" '! make_database goxl 2>/dev/null && [ -z "$created" ]'
check "settings for another server are ignored" \
  '[ "$(PGHOSTADDR=203.0.113.1 PGSERVICE=prod GOXL_DATABASE_URL=x bash -c "source \"$(dirname "$0")/database.sh\"; echo \"\${PGHOSTADDR-}\${PGSERVICE-}\${GOXL_DATABASE_URL-}\$PGHOST\"")" = localhost ]'
[ "$failed" = 0 ] && echo "Database safety: all passed" || echo "Database safety: FAILED"
exit $failed
