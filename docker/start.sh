#!/bin/sh
# Container entrypoint: migrate, make sure the official dataset is present (downloaded and SHA-256 verified),
# seed once, create the README demo logins (idempotent), then serve. Fails fast on any error.
set -eu
cd /srv/backend
python -m alembic upgrade head
python /srv/scripts/fetch_dataset.py --download
python /srv/scripts/seed_database.py --if-empty
if [ "${SEED_DEMO_USERS:-true}" = "true" ]; then python /srv/scripts/seed_demo_users.py; fi
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" --no-server-header
