#!/usr/bin/env bash
# Turns an empty Ubuntu 22.04/24.04 server (ARM or Intel, 4 GB of memory or more) into a running Saarthi. Safe to run again.
#   sudo DOMAIN=saarthi-cares.com MODE=sample bash server-setup.sh
# MODE=sample  a site that shows sample data (sample accounts get new private passwords)
# MODE=real    an empty site for a real practice
# Optional: PUBLIC_IP, REPO, WWW=1 (www.DOMAIN also points here).
# Secrets are made on this server and stay in /opt/app/.env. An existing .env is never changed.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this with sudo"; exit 1; }
DOMAIN=${DOMAIN:?set DOMAIN}; MODE=${MODE:?set MODE=sample or MODE=real}
[[ $DOMAIN =~ ^[a-z0-9.-]+$ ]] || { echo "DOMAIN should look like example.com"; exit 1; }
case $MODE in sample|real) ;; *) echo "MODE is sample or real"; exit 1 ;; esac
REPO=${REPO:-https://github.com/divyanshi-15/counselling-platform}
APP=/opt/app; BACKUPS=/opt/backups
step() { printf '\n== %s\n' "$*"; }

mem=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo); disk=$(df -Pm / | awk 'NR==2 {print $4}')
[ "$mem" -ge 3500 ] || { echo "This server has ${mem} MB of memory; at least 4 GB is needed"; exit 1; }
[ -f $APP/.env ] || [ "$disk" -ge 15000 ] || { echo "This server has ${disk} MB of free disk; at least 15 GB is needed"; exit 1; }
PUBLIC_IP=${PUBLIC_IP:-$(curl -4fsS -m 10 https://checkip.amazonaws.com)}
[[ $PUBLIC_IP =~ ^[0-9.]+$ ]] || { echo "Set PUBLIC_IP to this server's address"; exit 1; }

step "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q; apt-get install -yq ca-certificates curl git make openssl cron unattended-upgrades iptables-persistent
timedatectl set-timezone UTC || true
if [ -z "$(swapon --show --noheadings)" ]; then
  fallocate -l 2G /swapfile; chmod 600 /swapfile; mkswap /swapfile >/dev/null; swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

step "Firewall on this server (your provider's own network rules must allow the same ports)"
# Oracle's images end their rules with a REJECT, so ours go first.
open_port() { iptables -C INPUT -p "$1" --dport "$2" -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p "$1" --dport "$2" -j ACCEPT; }
open_port tcp 22; open_port tcp 80; open_port tcp 443; open_port tcp 3478; open_port udp 3478; open_port udp 49160:49300

step "Docker"
if ! docker compose version >/dev/null 2>&1; then
  netfilter-persistent save >/dev/null  # saved before Docker adds its own rules, which it makes again at every start
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc; chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release; echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -q; apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker

step "The deploy user"
id deploy >/dev/null 2>&1 || adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
keys=$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)/.ssh/authorized_keys
if [ -s "$keys" ]; then
  install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
  [ -s /home/deploy/.ssh/authorized_keys ] || install -m 600 -o deploy -g deploy "$keys" /home/deploy/.ssh/authorized_keys
  printf 'PasswordAuthentication no\nPermitRootLogin prohibit-password\n' > /etc/ssh/sshd_config.d/00-saarthi.conf  # only when a key is in place
  systemctl reload ssh || true
fi
install -d -m 755 -o deploy -g deploy $APP; install -d -m 700 -o deploy -g deploy $BACKUPS
as() { sudo -u deploy -H bash -c "cd $APP && $1"; }

step "The code"
if [ -d $APP/.git ]; then as "git pull --ff-only origin main"; else sudo -u deploy git clone -q "$REPO" $APP; fi

step "Settings"
if [ ! -f $APP/.env ]; then
  new=$APP/.env.new  # renamed when complete, so stopping halfway never leaves half the settings
  install -m 600 -o deploy -g deploy $APP/.env.example $new
  set_() { if grep -q "^$1=" $new; then sed -i "s|^$1=.*|$1=$2|" $new; else echo "$1=$2" >> $new; fi; }
  set_ DOMAIN "$DOMAIN"; set_ PUBLIC_BASE_URL "https://$DOMAIN"; set_ APP_ENV production; set_ SAARTHI_SERVER_IP "$PUBLIC_IP"
  app_pw=$(openssl rand -hex 32)
  set_ POSTGRES_PASSWORD "$(openssl rand -hex 32)"; set_ APP_DB_PASSWORD "$app_pw"
  set_ DATABASE_URL "postgresql+psycopg://app_user:$app_pw@postgres:5432/counselling"
  set_ JWT_SECRET "$(openssl rand -hex 32)"; set_ CLINICAL_KEYS "k1:$(openssl rand -base64 32)"
  set_ SMTP_HOST ""; set_ SMTP_USER ""; set_ SMTP_PASS ""; set_ SMTP_SECURE ""; set_ SMTP_PORT 587
  set_ SCHEDULER_ENABLED 1; set_ TRANSCRIBER off
  set_ TURN_URLS "turn:$DOMAIN:3478"; set_ STUN_URLS "stun:$DOMAIN:3478"; set_ TURN_EXTERNAL_IP "$PUBLIC_IP"; set_ TURN_SECRET "$(openssl rand -hex 32)"
  set_ COMPOSE_FILE docker-compose.yml:docker-compose.prod.yml; set_ COMPOSE_PROFILES video
  if [ "$MODE" = sample ]; then set_ DEMO_MODE 1; set_ FAKE_LLM 1; else set_ DEMO_MODE 0; set_ FAKE_LLM 0; fi  # sample data gets sample AI answers: no key, no cost
  [ "${WWW:-}" != 1 ] || set_ WWW_REDIRECT 1
  chown deploy:deploy $new; chmod 600 $new; mv $new $APP/.env
fi

step "Build and start (the first time takes several minutes)"
as "PULLED=1 ./deploy.sh"
if [ "$MODE" = sample ] && [ ! -e /home/deploy/sample-accounts.txt ]; then
  as "docker compose run --rm -T --no-deps api python -m backend.scripts.seed >/dev/null"
  as "umask 077; docker compose run --rm -T --no-deps api python -m backend.scripts.rotate_seed_passwords > /home/deploy/sample-accounts.new && mv /home/deploy/sample-accounts.new /home/deploy/sample-accounts.txt"
elif [ "$MODE" = real ]; then
  as "docker compose run --rm -T --no-deps api python -m backend.scripts.load_kb"
fi

step "Nightly backup, and one now that is tested"
echo "30 2 * * * deploy cd $APP && ./backup.sh >> $BACKUPS/backup.log 2>&1" > /etc/cron.d/saarthi-backup; chmod 644 /etc/cron.d/saarthi-backup
as "./backup.sh"
[ "$MODE" = real ] || as "./backup.sh --test-restore"

step "Done"
echo "Point the A record of $DOMAIN at $PUBLIC_IP. The HTTPS certificate is made by itself a few minutes after that."
echo "Keep a copy of the CLINICAL_KEYS line of $APP/.env somewhere safe that is not this server: without it, backups cannot be read."
if [ "$MODE" = sample ]; then echo "Passwords of the sample accounts: /home/deploy/sample-accounts.txt"; else echo "Make the first admin: cd $APP && make create-admin EMAIL=you@example.com"; fi
