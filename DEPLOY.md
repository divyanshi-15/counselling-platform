# Deploy notes

Server: `/opt/app` (user `deploy`), Docker Compose, Caddy terminates HTTPS. Secrets live only in `/opt/app/.env` (chmod 600).

- **Update:** `ssh deploy@HOST`, then `/opt/app/deploy.sh` (pull, build, up, migrate, health check).
- **Logs:** `cd /opt/app && docker compose logs -f --tail=100 api` (also `caddy`, `postgres`). Docker rotates logs (10 MB x 3).
- **Backups:** nightly 02:30 UTC via cron (`/opt/app/backup.sh`) into `/opt/backups`, 7 days kept. Verify: `/opt/app/backup.sh --test-restore`.
- **Restore:** `gunzip -c /opt/backups/db-<ts>.sql.gz | docker compose exec -T postgres psql -U postgres -d counselling` into an empty database (drop and recreate it first, with `CREATE EXTENSION vector`). Uploads: `docker compose exec -T api tar -C /data/uploads -xzf - < /opt/backups/uploads-<ts>.tar.gz`.
- **Rotate the API key:** edit `ANTHROPIC_API_KEY` in `/opt/app/.env`, then `docker compose up -d api`. Revoke the old key in the Anthropic console.
- **Switch to a real domain:** point its A record at the server, set `DOMAIN` and `PUBLIC_BASE_URL` in `.env`, then `docker compose up -d`. Caddy issues the certificate automatically (ports 80/443 must be open).
- **Seeded accounts:** `python -m backend.scripts.rotate_seed_passwords` rotates any account still on a seeded default password.
- **Production settings:** set `APP_ENV=production`, `DEMO_MODE=0` and a private `JWT_SECRET` (`openssl rand -hex 32`) in `/opt/app/.env`. With `APP_ENV=production` the api refuses to start on the placeholder secret. Changing the secret signs everyone out once.
- **Clinical encryption key:** set `CLINICAL_KEYS` (see `.env.example`) before this version is deployed; the migration encrypts existing rows with it. **Keep a copy somewhere other than the server and the database backups. Without the key, notes, plans, journals and answers cannot be recovered.** To rotate: add the new key first, `docker compose up -d`, run `docker compose run --rm api python -m backend.scripts.reencrypt` until it reports 0, then drop the old key. Backups made before a rotation still need the old key.
- **Video:** set `TURN_URLS=turn:<domain>:3478`, `STUN_URLS=stun:<domain>:3478`, `TURN_EXTERNAL_IP` and a random `TURN_SECRET`, open port 3478 (TCP and UDP) and UDP 49160-49300, then run `docker compose --profile video up -d`. Without the relay, calls fail on many mobile and office networks.
- **Note-taker:** the worker downloads its speech model once (about 500 MB) and needs about 2 GB of free memory. On a small server set `TRANSCRIBER=off`.
- **Password reset:** set `ACCOUNT_EMAILS=1` after a test message from the configured SMTP mailbox has arrived; until then the reset page points people to the contact form.
- **www:** with `WWW_REDIRECT=1` in `.env` (set on the server only), `www.$DOMAIN` gets its own certificate and 301-redirects to the bare domain; leave it unset for domains without a www record (e.g. DuckDNS).
- **Database roles:** the app connects as the restricted `app_user` role (row-level security applies to it); migrations run as `POSTGRES_USER`. Set `APP_DB_PASSWORD` in `/opt/app/.env` to a long random value **before** the first deploy of this version: the migration creates the role with it and refuses to run in production without it. `deploy.sh` now builds, starts only postgres and redis, runs the migrations as the owner, and then starts the app, because the app cannot connect until the role exists.
