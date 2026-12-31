#!/bin/sh
# While the image is built: make a small database inside it and fill it with the invented
# company, so the demonstration opens with the same data every time it starts.
set -eu
BIN=$(ls -d /usr/lib/postgresql/*/bin)
"$BIN/initdb" -D /srv/data/db -U postgres -A trust -E UTF8 --locale=C.UTF-8 >/dev/null
cat >> /srv/data/db/postgresql.conf <<'CONF'
listen_addresses = ''
unix_socket_directories = '/srv/data'
shared_buffers = 48MB
max_connections = 40
jit = off
synchronous_commit = off
CONF
# Keys for invented data only, made anew for every image.
python - > /srv/data/keys <<'PY'
import base64, os, secrets
print("export GOXL_DATA_ENCRYPTION_KEYS=d1:" + base64.b64encode(os.urandom(32)).decode())
print("export GOXL_SECRET_KEY=" + secrets.token_urlsafe(48))
PY
"$BIN/pg_ctl" -D /srv/data/db -l /srv/data/log -w start >/dev/null
"$BIN/psql" -q -h /srv/data -U postgres -d postgres <<'SQL'
CREATE ROLE goxl_owner LOGIN BYPASSRLS;
CREATE ROLE goxl_app LOGIN NOBYPASSRLS;
CREATE DATABASE goxl OWNER goxl_owner;
SQL
"$BIN/psql" -q -h /srv/data -U postgres -d goxl -c 'GRANT CREATE, USAGE ON SCHEMA public TO goxl_owner'
. /srv/deploy/inside.sh
python -W ignore -m app.demo.host fill
"$BIN/vacuumdb" -q -h /srv/data -U postgres --analyze goxl
"$BIN/pg_ctl" -D /srv/data/db -m fast -w stop >/dev/null
rm -f /srv/data/log
