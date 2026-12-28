#!/usr/bin/env bash
# Redeploy the SACCO staging stack: pull, build, DB roles, migrate (platform,
# then every provisioned tenant schema), restart.
# Run as the deploy user on the VPS, from the repo root.
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.staging.yml --env-file .env.staging"

[ -f .env.staging ] || { echo "ERROR: .env.staging missing. Run scripts/gen_staging_env.sh first." >&2; exit 1; }
for key in DB_OWNER_PASSWORD DB_APP_PASSWORD; do
  grep -q "^${key}=." .env.staging || {
    echo "ERROR: ${key} missing from .env.staging. Run scripts/add_db_role_secrets.sh first." >&2
    exit 1
  }
done

echo "==> Pulling latest code"
git pull --ff-only

echo "==> Building images"
$COMPOSE build

echo "==> Setting up DB roles (sacco_owner / sacco_app)"
$COMPOSE run --rm db-roles

echo "==> Running platform migrations"
$COMPOSE run --rm migrate

echo "==> Running tenant migrations"
$COMPOSE run --rm migrate python -m scripts.migrate_all_tenants

echo "==> Starting services"
$COMPOSE up -d

echo "==> Status"
$COMPOSE ps
echo "Deploy complete. Portal: https://staging.$(grep '^STAGING_DOMAIN=' .env.staging | cut -d= -f2)"
