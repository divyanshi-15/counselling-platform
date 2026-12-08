#!/usr/bin/env bash
# One-command update: git pull, build, migrate (as the table owner), up -d, health check.
# The app connects as the restricted app_user role, which the migrations create, so they run before the app starts.
set -euo pipefail
cd "$(dirname "$0")"
git pull --ff-only origin main
docker compose build
docker compose up -d --wait postgres redis
docker compose run --rm --no-deps api sh -c 'OWNER_DATABASE_URL=postgresql+psycopg://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/$POSTGRES_DB alembic -c backend/alembic.ini upgrade head'
docker compose up -d
for i in $(seq 1 30); do
  docker compose exec -T api python -c "import urllib.request as u; u.urlopen('http://localhost:8000/health', timeout=3)" >/dev/null 2>&1 && break
  [ "$i" = 30 ] && { echo "api did not become healthy"; docker compose logs --tail=30 api; exit 1; }
  sleep 2
done
docker compose ps
echo "deploy OK"
