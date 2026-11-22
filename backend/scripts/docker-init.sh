#!/usr/bin/env bash
# Run by the postgres image on first start (docker-entrypoint-initdb.d).
set -euo pipefail
export PGUSER="${POSTGRES_USER:-postgres}" PGHOST=/var/run/postgresql
/goxl-scripts/create-db.sh goxl
/goxl-scripts/create-db.sh goxl_test
