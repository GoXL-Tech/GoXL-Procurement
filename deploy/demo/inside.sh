# The settings that point at the database inside the image.
. /srv/data/keys
export GOXL_DATABASE_URL="postgresql+psycopg://goxl_app@/goxl?host=/srv/data"
export GOXL_DATABASE_OWNER_URL="postgresql+psycopg://goxl_owner@/goxl?host=/srv/data"
export GOXL_STORAGE_LOCAL_DIR=/srv/data/files
