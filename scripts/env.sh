# Sourced by deploy.sh, backup.sh and restore.sh, from the project folder. Reads .env without running it.
env_value() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 || true; }
PGUSER_=$(env_value POSTGRES_USER); PGUSER_=${PGUSER_:-postgres}
PGDB_=$(env_value POSTGRES_DB); PGDB_=${PGDB_:-counselling}
owner_url() { local p; p=$(env_value POSTGRES_PASSWORD); echo "postgresql+psycopg://$PGUSER_:${p:-postgres}@postgres:5432/${1:-$PGDB_}"; }
psql_() { local db=$1; shift; docker compose exec -T postgres psql -U "$PGUSER_" -d "$db" -v ON_ERROR_STOP=1 -q "$@"; }
# The password goes in through standard input, never on a command line.
app_role() {
  local p; p=$(env_value APP_DB_PASSWORD); p=${p:-app_user}
  printf "DO \$\$ BEGIN CREATE ROLE app_user; EXCEPTION WHEN duplicate_object THEN NULL; END \$\$;\nALTER ROLE app_user LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '%s';\n" "${p//\'/\'\'}" | psql_ postgres
}
wait_healthy() {
  for _ in $(seq 1 45); do
    docker compose exec -T api python -c "import urllib.request as u; u.urlopen('http://localhost:8000/health', timeout=3)" >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "the app did not become healthy" >&2; docker compose logs --tail=30 api >&2; return 1
}
