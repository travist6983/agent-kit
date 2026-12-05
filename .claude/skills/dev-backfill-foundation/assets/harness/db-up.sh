#!/bin/sh
# Start the throwaway Postgres and build the test databases from the schema baseline and the
# lookup seeds. One database for plain runs, one per StrykerJS worker, all cloned from a template.
# Usage: sh tests/harness/db-up.sh [workers]      (run from the app root)
set -eu
WORKERS="${1:-4}"
cfg() { node -e "const c=require('./backfill.config.json');console.log($1)"; }
NAME="$(cfg "new URL(c.database.url).pathname.slice(1)")"
SCHEMA="$(cfg "c.database.schema")"
SEEDS="$(cfg "c.database.seeds.join(' ')")"
psql_db() { docker compose exec -T db psql -q -U postgres -v ON_ERROR_STOP=1 "$@"; }

docker compose up -d --wait db
psql_db -d postgres -c "DROP DATABASE IF EXISTS ${NAME}_tpl WITH (FORCE)" -c "CREATE DATABASE ${NAME}_tpl"
psql_db -d "${NAME}_tpl" < "$SCHEMA" >/dev/null
for seed in $SEEDS; do psql_db -d "${NAME}_tpl" < "$seed" >/dev/null; done
for db in "$NAME" $(i=0; while [ "$i" -lt "$WORKERS" ]; do echo "${NAME}_w$i"; i=$((i+1)); done); do
  psql_db -d postgres -c "DROP DATABASE IF EXISTS $db WITH (FORCE)" -c "CREATE DATABASE $db TEMPLATE ${NAME}_tpl"
done
echo "test databases ready: $NAME and $WORKERS worker copies"
