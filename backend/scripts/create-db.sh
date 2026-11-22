#!/usr/bin/env bash
# Create a database owned by goxl_owner and lock down its public schema.
# Usage: scripts/create-db.sh <dbname>   (connection taken from PG* env vars, superuser)
set -euo pipefail
db="${1:?database name}"
here="$(cd "$(dirname "$0")" && pwd)"
psql -v ON_ERROR_STOP=1 -q -d postgres -f "$here/init-db.sql"
if ! psql -tAq -d postgres -c "SELECT 1 FROM pg_database WHERE datname = '$db'" | grep -q 1; then
  psql -v ON_ERROR_STOP=1 -q -d postgres -c "CREATE DATABASE \"$db\" OWNER goxl_owner"
fi
psql -v ON_ERROR_STOP=1 -q -d "$db" <<SQL
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO goxl_owner;
GRANT USAGE ON SCHEMA public TO goxl_app;
SQL
echo "database $db ready"
