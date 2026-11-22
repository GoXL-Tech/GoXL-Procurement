#!/usr/bin/env bash
# Run a throwaway PostgreSQL 16 for development without Docker.
# Data lives in backend/.pgdata (git-ignored). Port 5433 to avoid clashing with a system server.
# Usage: scripts/local-postgres.sh start|stop|status
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
data="$root/.pgdata"
port="${PGPORT_LOCAL:-5433}"
bin="${PG_BIN:-$(ls -d /usr/lib/postgresql/16/bin 2>/dev/null || dirname "$(command -v pg_ctl)")}"
run() { if [ "$(id -u)" = 0 ]; then runuser -u postgres -- "$@"; else "$@"; fi; }
case "${1:-start}" in
  start)
    if [ ! -d "$data" ]; then
      mkdir -p "$data"; [ "$(id -u)" = 0 ] && chown postgres "$data"
      run "$bin/initdb" -D "$data" -U postgres --auth=trust -E UTF8 >/dev/null
    fi
    run "$bin/pg_ctl" -D "$data" -o "-p $port -k /tmp" -l "$data/server.log" -w start >/dev/null
    export PGHOST=localhost PGPORT="$port" PGUSER=postgres
    "$here/create-db.sh" goxl
    "$here/create-db.sh" goxl_test
    echo "PostgreSQL running on localhost:$port"
    ;;
  stop) run "$bin/pg_ctl" -D "$data" -w stop ;;
  status) run "$bin/pg_ctl" -D "$data" status ;;
esac
