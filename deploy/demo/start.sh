#!/bin/sh
# With GOXL_DATABASE_URL set, use that database: what people add stays. Without it, use the
# one inside the image: what people add is there until the server sleeps or restarts.
set -eu
if [ -z "${GOXL_DATABASE_URL:-}" ]; then
  . /srv/deploy/inside.sh
  "$(ls -d /usr/lib/postgresql/*/bin)/pg_ctl" -D /srv/data/db -w start
fi
: "${GOXL_PUBLIC_BASE_URL:=${RENDER_EXTERNAL_URL:-http://localhost:8000}}"
export GOXL_PUBLIC_BASE_URL
exec python -W ignore -m app.demo.host
