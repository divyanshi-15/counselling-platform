# Deploy notes

## A new server

1. Get an Ubuntu 24.04 server with 4 GB of memory or more. Free option: Oracle Cloud Always Free, shape `VM.Standard.A1.Flex`, 2 OCPU and 12 GB. Oracle may take back a free server that stays under 20% use for a week; moving the account to Pay As You Go prevents that and costs nothing inside the free limits.
2. In the provider's network rules allow from anywhere: TCP 22, 80, 443, 3478 and UDP 3478, 49160-49300.
3. On the server:

```bash
curl -fsSLO https://raw.githubusercontent.com/divyanshi-15/counselling-platform/main/scripts/server-setup.sh
sudo DOMAIN=saarthi-cares.com MODE=sample bash server-setup.sh
```

`MODE=sample` shows sample data, with ready-made AI answers and new private passwords in `/home/deploy/sample-accounts.txt`. `MODE=real` starts empty for a real practice; then run `make create-admin EMAIL=you@example.com`. The script makes every secret on the server, sets up the firewall, video relay and nightly backup, and can be run again safely.

4. Point the domain's A record at the server. The certificate follows by itself.
5. Copy the `CLINICAL_KEYS` line of `/opt/app/.env` to a safe place that is not the server.

## Running it

Server: `/opt/app` (user `deploy`), Docker Compose, Caddy terminates HTTPS. Secrets live only in `/opt/app/.env` (chmod 600).

- **Update:** `ssh deploy@HOST`, then `/opt/app/deploy.sh` (pull, build, back up, migrate, start, health check, and a check that encrypted text can be read).
- **Logs:** `cd /opt/app && docker compose logs -f --tail=100 api` (also `caddy`, `postgres`). `docker-compose.prod.yml` keeps 10 MB x 3 per service.
- **Backups:** nightly 02:30 UTC via cron (`/opt/app/backup.sh`) into `/opt/backups`, 7 days kept, readable only by `deploy`. Verify: `/opt/app/backup.sh --test-restore`. A lost server loses these too: set `BACKUP_COPY_TO=user@host:folder` and `BACKUP_PASSPHRASE` in `.env` to send an encrypted copy elsewhere, and `BACKUP_PING_URL` to be told when a night is missed.
- **Restore:** `./restore.sh /opt/backups/db-<ts>.sql.gz /opt/backups/uploads-<ts>.tar.gz`. On a new server, put the old `.env` in place first. The data that was there is kept under another name.
- **Rotate the API key:** edit `ANTHROPIC_API_KEY` in `/opt/app/.env`, then `docker compose up -d api`. Revoke the old key in the Anthropic console.
- **Switch to a real domain:** point its A record at the server, set `DOMAIN` and `PUBLIC_BASE_URL` in `.env`, then `docker compose up -d`. Caddy issues the certificate automatically (ports 80/443 must be open).
- **Admin password lost:** `make reset-admin EMAIL=...` on the server.
- **Seeded accounts:** `python -m backend.scripts.rotate_seed_passwords` rotates any account still on a seeded default password.
- **Production settings:** set `APP_ENV=production`, `DEMO_MODE=0` and a private `JWT_SECRET` (`openssl rand -hex 32`) in `/opt/app/.env`. With `APP_ENV=production` the api refuses to start on the placeholder secret. Changing the secret signs everyone out once.
- **Clinical encryption key:** set `CLINICAL_KEYS` (see `.env.example`) before this version is deployed; the migration encrypts existing rows with it. **Keep a copy somewhere other than the server and the database backups. Without the key, notes, plans, journals and answers cannot be recovered.** To rotate: add the new key first, `docker compose up -d`, run `docker compose run --rm api python -m backend.scripts.reencrypt` until it reports 0, then drop the old key. Backups made before a rotation still need the old key.
- **Video:** set `TURN_URLS=turn:<domain>:3478`, `STUN_URLS=stun:<domain>:3478`, `TURN_EXTERNAL_IP` and a random `TURN_SECRET`, open port 3478 (TCP and UDP) and UDP 49160-49300, then run `docker compose --profile video up -d`. Without the relay, calls fail on many mobile and office networks.
- **Note-taker:** the worker downloads its speech model once (about 500 MB) and needs about 2 GB of free memory. On a small server set `TRANSCRIBER=off`.
- **Password reset:** set `ACCOUNT_EMAILS=1` after a test message from the configured SMTP mailbox has arrived; until then the reset page points people to the contact form.
- **www:** with `WWW_REDIRECT=1` in `.env` (set on the server only), `www.$DOMAIN` gets its own certificate and 301-redirects to the bare domain; leave it unset for domains without a www record (e.g. DuckDNS).
- **Database roles:** the app connects as the restricted `app_user` role (row-level security applies to it); migrations run as `POSTGRES_USER`. Set `APP_DB_PASSWORD` in `/opt/app/.env` to a long random value **before** the first deploy of this version: the migration creates the role with it and refuses to run in production without it. Changing it later is enough: `deploy.sh` sets it on the role each time. `deploy.sh` builds, starts only postgres and redis, runs the migrations as the owner, and then starts the app, because the app cannot connect until the role exists.
