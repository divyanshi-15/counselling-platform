#!/usr/bin/env bash
# One-command update: git pull, build, back up, migrate (as the table owner), start, check that the data can be read.
# The app connects as the restricted app_user role. Its password is set again each time, so changing it in .env is enough.
set -euo pipefail
cd "$(dirname "$0")"
if [ -z "${PULLED:-}" ]; then
  git pull --ff-only origin main
  PULLED=1 exec ./deploy.sh  # carry on with the version that was just pulled
fi
. scripts/env.sh
if [ "$(env_value APP_ENV)" = production ]; then
  for pair in "POSTGRES_PASSWORD postgres" "APP_DB_PASSWORD app_user" "JWT_SECRET change-me-in-production"; do
    read -r name example <<< "$pair"; value=$(env_value "$name")
    [ -n "$value" ] && [ "$value" != "$example" ] || { echo "$name in .env is empty or still the example value"; exit 1; }
  done
  [ -n "$(env_value CLINICAL_KEYS)" ] || { echo "CLINICAL_KEYS in .env is empty"; exit 1; }
fi
docker compose build
docker compose up -d --wait postgres redis
if [ "$(psql_ "$PGDB_" -Atc "select to_regclass('public.alembic_version') is not null")" = t ] && [ -w "${BACKUP_DIR:-/opt/backups}" ]; then
  ./backup.sh  # before anything changes
fi
app_role
docker compose run --rm -T --no-deps -e OWNER_DATABASE_URL="$(owner_url)" api alembic -c backend/alembic.ini upgrade head
docker compose run --rm -T --no-deps --user root worker sh -c 'chown -R 1000:1000 /data/uploads /data/models'
docker compose up -d
wait_healthy
docker compose exec -T api python -m backend.scripts.check_data
docker compose ps
echo "deploy OK"
