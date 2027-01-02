#!/bin/bash
# Run once by the postgres image, when its disk is still empty: the two roles the system uses,
# with this installation's own passwords, and its database.
#   goxl_owner  changes the tables and reads across companies; only `migrate` and `scheduler`
#   goxl_app    serves people; every row-level rule applies to it
set -euo pipefail
psql -v ON_ERROR_STOP=1 -q -U postgres -d postgres \
  -v owner="$GOXL_OWNER_DB_PASSWORD" -v app="$GOXL_APP_DB_PASSWORD" <<'SQL'
CREATE ROLE goxl_owner LOGIN PASSWORD :'owner' NOSUPERUSER BYPASSRLS;
CREATE ROLE goxl_app LOGIN PASSWORD :'app' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE goxl OWNER goxl_owner;
\connect goxl
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO goxl_owner;
GRANT USAGE ON SCHEMA public TO goxl_app;
SQL
