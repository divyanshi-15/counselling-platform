#!/usr/bin/env bash
# Puts a backup in place of the current data:  ./restore.sh /opt/backups/db-<ts>.sql.gz /opt/backups/uploads-<ts>.tar.gz
# On a new server: copy .env from the old one first (without its CLINICAL_KEYS the notes cannot be read), then run this.
set -euo pipefail
cd "$(dirname "$0")"
. scripts/env.sh
dump=${1:?which db-*.sql.gz?}; uploads=${2:-}
gzip -t "$dump"; [ -z "$uploads" ] || gzip -t "$uploads"
if [ "${YES:-}" != 1 ]; then
  read -r -p "This replaces everything in the database '$PGDB_' with $dump. Type REPLACE to go on: " answer
  [ "$answer" = REPLACE ] || { echo "nothing was changed"; exit 1; }
fi
docker compose build -q
docker compose up -d --wait postgres redis
docker compose stop api worker
app_role  # a dump does not contain roles, and without this one the app cannot connect
# Filled next to the current database and swapped in only when it is complete.
psql_ postgres -c "DROP DATABASE IF EXISTS restore_new" -c "CREATE DATABASE restore_new" 2>/dev/null
psql_ restore_new -c "CREATE EXTENSION IF NOT EXISTS vector"
gunzip -c "$dump" | psql_ restore_new >/dev/null
docker compose run --rm -T --no-deps -e OWNER_DATABASE_URL="$(owner_url restore_new)" -e DATABASE_URL="$(owner_url restore_new)" api \
  sh -c 'alembic -c backend/alembic.ini upgrade head && python -m backend.scripts.check_data'
old="before_restore_$(date -u +%Y%m%d%H%M%S)"
psql_ postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$PGDB_'" >/dev/null
psql_ postgres -c "ALTER DATABASE \"$PGDB_\" RENAME TO $old" -c "ALTER DATABASE restore_new RENAME TO \"$PGDB_\""
[ -z "$uploads" ] || docker compose run --rm -T --no-deps --user root api sh -c 'tar -C /data/uploads -xzf - && chown -R 1000:1000 /data/uploads' < "$uploads"
docker compose up -d
wait_healthy
docker compose exec -T api python -m backend.scripts.check_data
echo "restore OK. The earlier data is kept as the database '$old'; drop it when you are sure."
