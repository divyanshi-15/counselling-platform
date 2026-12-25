#!/usr/bin/env bash
# Nightly: database + uploaded files into /opt/backups, 7 days kept.
#   backup.sh --test-restore   restores the newest dump into a temporary database and opens its encrypted text
# Set in .env to also keep a copy elsewhere (a lost server otherwise loses its backups too):
#   BACKUP_COPY_TO=user@host:folder   BACKUP_PASSPHRASE=<long, kept somewhere else as well>   BACKUP_PING_URL=<called after success>
set -euo pipefail
umask 077
cd "$(dirname "$0")"
. scripts/env.sh
DEST=${BACKUP_DIR:-/opt/backups}
if [ "${1:-}" = "--test-restore" ]; then
  f=$(ls -1t "$DEST"/db-*.sql.gz | head -1)
  trap 'psql_ postgres -c "DROP DATABASE IF EXISTS restore_test" >/dev/null' EXIT
  psql_ postgres -c "DROP DATABASE IF EXISTS restore_test" -c "CREATE DATABASE restore_test" >/dev/null 2>&1
  psql_ restore_test -c "CREATE EXTENSION IF NOT EXISTS vector" >/dev/null
  gunzip -c "$f" | psql_ restore_test >/dev/null
  n=$(psql_ restore_test -Atc "select count(*) from users")
  [ "$n" -gt 0 ] || { echo "RESTORE FAIL ($f): no accounts in it"; exit 1; }
  docker compose run --rm -T --no-deps -e DATABASE_URL="$(owner_url restore_test)" api python -m backend.scripts.check_data || { echo "RESTORE FAIL ($f)"; exit 1; }
  echo "RESTORE PASS ($f, users=$n)"
  exit 0
fi
mkdir -p "$DEST"
ts=$(date -u +%Y%m%dT%H%M%SZ)
# Written under a fixed name first and renamed when complete, so half a backup never looks like a whole one.
docker compose exec -T postgres pg_dump -U "$PGUSER_" -d "$PGDB_" | gzip > "$DEST/unfinished-db"
docker compose run --rm -T --no-deps --user root api tar -C /data/uploads -czf - . > "$DEST/unfinished-uploads"
gzip -t < "$DEST/unfinished-db"; gzip -t < "$DEST/unfinished-uploads"
mv "$DEST/unfinished-db" "$DEST/db-$ts.sql.gz"; mv "$DEST/unfinished-uploads" "$DEST/uploads-$ts.tar.gz"
find "$DEST" -maxdepth 1 -type f \( -name 'db-*.sql.gz' -o -name 'uploads-*.tar.gz' \) -mtime +7 -delete
to=$(env_value BACKUP_COPY_TO); pass=$(env_value BACKUP_PASSPHRASE)
if [ -n "$to" ]; then
  [ -n "$pass" ] || { echo "BACKUP_COPY_TO needs BACKUP_PASSPHRASE: copies leave this server only encrypted"; exit 1; }
  for f in "db-$ts.sql.gz" "uploads-$ts.tar.gz"; do
    # open again with: PASS=... openssl enc -d -aes-256-cbc -pbkdf2 -pass env:PASS -in FILE.enc -out FILE
    PASS=$pass openssl enc -aes-256-cbc -pbkdf2 -pass env:PASS -in "$DEST/$f" | ssh -o BatchMode=yes "${to%%:*}" "umask 077; cat > '${to#*:}/$f.enc'"
  done
fi
ping=$(env_value BACKUP_PING_URL); [ -z "$ping" ] || curl -fsS -m 10 -o /dev/null "$ping" || echo "the backup is fine, but the ping failed"
echo "backup $ts OK"
