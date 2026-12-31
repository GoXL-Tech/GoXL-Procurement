#!/usr/bin/env bash
# Browser checks for the Notification Center against the real back end and a throwaway
# database. The kit is Material Master's: how the database is made and deleted, and what is
# needed to run it, is described in ../../material-master/tests/run.sh.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
SCREEN="$(dirname "$here")" exec "$here/../../material-master/tests/run.sh" session
