# The throwaway database of one test run. Sourced by run.sh and database_test.sh.
#
# Each run makes its own database under a name nobody has used, and deletes only that one.
# `created` is set after PostgreSQL has confirmed that this run made it, and nothing is ever
# dropped while it is empty: CREATE DATABASE fails if the name exists, so a database that was
# there before can neither be reused nor deleted.

# Settings that could send psql or the back end to some other server.
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGDATABASE PGPASSWORD PGOPTIONS
for name in $(compgen -e GOXL_ || true); do unset "$name"; done
export PGHOST=localhost PGPORT="${PGPORT_LOCAL:-5433}" PGUSER=postgres
created=""

new_name() { echo "goxl_material_ui_$(date +%s)_$$_$(od -An -N6 -tx1 /dev/urandom | tr -d ' \n')"; }

make_database() {
  local name="$1"
  [[ "$name" =~ ^goxl_material_ui_[a-z0-9_]+$ ]] || { echo "bad database name: $name" >&2; return 1; }
  psql -q -v ON_ERROR_STOP=1 -d postgres -c "CREATE DATABASE \"$name\" OWNER goxl_owner" || {
    echo "Could not create $name on localhost:$PGPORT. Is it running? (cd backend && make db)" >&2
    return 1
  }
  created="$name"
  # The same rights as backend/scripts/create-db.sh, which is not used because it carries on
  # quietly when the database already exists.
  psql -q -v ON_ERROR_STOP=1 -d "$name" -c "REVOKE ALL ON SCHEMA public FROM PUBLIC" \
    -c "ALTER SCHEMA public OWNER TO goxl_owner" -c "GRANT USAGE ON SCHEMA public TO goxl_app"
}

drop_database() {
  [ -n "$created" ] || return 0
  psql -q -d postgres -c "DROP DATABASE \"$created\" WITH (FORCE)" && created=""
}
