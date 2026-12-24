#!/usr/bin/env bash
# Run the backend suite in parallel shards. Each shard has its own database and Redis index, so they cannot interfere.
#   scripts/test.sh [owner|rls] [pytest args or files...]      SHARDS=6 by default
# `rls` connects as the restricted app_user role, so row-level security applies to every query.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=owner
case "${1:-}" in owner|rls) mode=$1; shift ;; esac
shards=${SHARDS:-6}
[ "$shards" -le 6 ] || { echo "SHARDS must be 6 or less"; exit 2; }

files=(); opts=()
for a in "$@"; do if [ -e "${a%%::*}" ]; then files+=("$a"); else opts+=("$a"); fi; done
if [ ${#files[@]} -eq 0 ]; then
  while IFS= read -r f; do files+=("$f"); done < <(find tests -name 'test_*.py' | sort)
fi
[ ${#files[@]} -ge "$shards" ] || shards=${#files[@]}

# Biggest files first, each to the lightest shard.
plan=$(for f in "${files[@]}"; do echo "$(wc -c < "${f%%::*}") $f"; done | sort -rn |
  awk -v n="$shards" '{m=1; for(i=2;i<=n;i++) if(w[i]<w[m]) m=i; w[m]+=$1; print m, $2}')

user=postgres:postgres; first=1
[ "$mode" = rls ] && { user=app_user:app_user; first=7; }   # rls and owner runs can go side by side
out=$(mktemp -d); trap 'rm -rf "$out"' EXIT
pids=()
for i in $(seq 1 "$shards"); do
  db="counselling_test_${mode}_$i"
  # Always a fresh database: only ever these counselling_test_<mode>_<n> names, never a real one.
  docker compose exec -T postgres sh -c "dropdb -U \"\$POSTGRES_USER\" --if-exists --force $db && createdb -U \"\$POSTGRES_USER\" $db" >/dev/null 2>&1
  shard=(); while read -r n f; do [ "$n" = "$i" ] && shard+=("$f"); done <<< "$plan"
  docker compose run --rm -T --no-deps -v "$PWD:/app" -e PYTHONPATH=/app -e OMP_NUM_THREADS=1 \
    -e DATABASE_URL="postgresql+psycopg://$user@postgres:5432/$db" \
    -e OWNER_DATABASE_URL="postgresql+psycopg://postgres:postgres@postgres:5432/$db" \
    -e REDIS_URL="redis://redis:6379/$((first + i))" \
    api pytest -q -p no:cacheprovider ${opts[@]+"${opts[@]}"} "${shard[@]}" > "$out/$i" 2>&1 &
  pids+=($!)
done
status=0
for i in $(seq 1 "$shards"); do
  if wait "${pids[$((i - 1))]}"; then { grep -E "^[0-9.]+s (call|setup|teardown)" "$out/$i" || true; echo "[$mode $i/$shards] $(tail -1 "$out/$i")"; }
  else status=1; echo "[$mode $i/$shards] FAILED"; tail -"${LINES_ON_FAIL:-60}" "$out/$i"; fi
done
exit $status
