#!/usr/bin/env bash
# Capimax PropShare — release the Control Center (the client's admin-panel letter) and the
# financial, technical and rights records (the client's records letter of 2026-12-15):
#   * /control-center: executive dashboard, 360 files, search, reconciliation, exceptions,
#     after-sales, data quality, report library, background downloads, schedules, month-end
#     history, funding pack, audit log, staff roles; Arabic and English;
#   * records: expenses, service provider fees, technical assets and renewals, rights register,
#     operating result; withdrawals, owner submissions and support tickets in the center;
#   * database: migrations 0051-0080 (columns, tables and backfills; nothing is dropped);
#   * logout clears the refresh cookie.
#
# Run as root, AFTER pulling the code:
#   cd /opt/capimax/app && sudo -u deploy git pull --ff-only && bash backend/scripts/release_control_center.sh
#
# In order (safe to run again):
#   1. preflight: layout, clean tree, the new code on disk, database between 0050 and 0080
#   2. database backup (pg_dump) before anything changes
#   3. site build, beside the live one (the live site keeps running)
#   4. downloads folder (CC_EXPORT_DIR) outside the code folder
#   5. database: migrations 0051-0080
#   6. the API restarts on the new code
#   7. checks: new routes, the center needs an account, the records lists are seeded
#   8. scheduled job: POST /api/v1/cc/exports/run every 5 minutes (downloads, schedules,
#      month-end history, data quality, recurring expenses, renewal and rights alerts)
#   9. new site live
#
# Rollback: sudo -u deploy git -C /opt/capimax/app checkout 2cfed23, systemctl restart capimax,
#   previous site back from dist.old-<stamp>; the database from the backup of step 2 if needed.
set -Eeuo pipefail

APP=/opt/capimax/app
BE=$APP/backend
VENV=/opt/capimax/venv
ENVF=$BE/.env
DB=capimaxpropshare
SERVICE=capimax
APP_USER=deploy
API_LOCAL=http://127.0.0.1:8000
BACKUPS=/opt/capimax/backups
EXPORTS=/opt/capimax/storage/cc-exports
STAMP=$(date -u +%Y%m%d-%H%M%S)

say()  { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
ok()   { printf '   \033[32mok\033[0m  %s\n' "$*"; }
warn() { printf '   \033[33m!!\033[0m  %s\n' "$*"; }
die()  { printf '\n\033[1;31mSTOPPED: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'die "line $LINENO: $BASH_COMMAND"' ERR

as_app() { sudo -u "$APP_USER" -H "$@"; }
psql_db() { sudo -u postgres psql -d "$DB" -v ON_ERROR_STOP=1 -qtA "$@"; }
rev() { (cd "$BE" && as_app "$VENV/bin/alembic" current 2>/dev/null | awk '{print $1}' | tail -1); }
env_get() { grep -E "^$1=" "$ENVF" | tail -1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'; }
end_with_newline() {  # so an append never glues onto a last line typed without Enter
  [ -s "$1" ] && [ -n "$(tail -c1 "$1")" ] && printf '\n' >> "$1"
  return 0
}

# ---------------------------------------------------------------------------------------------
say "1. Preflight"
[ "$(id -u)" = 0 ] || die "run this as root"
[ -d "$APP/.git" ] && [ -f "$ENVF" ] && [ -x "$VENV/bin/python" ] || die "unexpected server layout"
for f in alembic/versions/0051_user_residence_signup_source.py alembic/versions/0066_staff_roles.py \
         alembic/versions/0076_records_foundation.py alembic/versions/0080_rights.py \
         app/api/routes/control.py app/api/routes/control_records.py \
         app/services/control/rec_daily.py scripts/provision_cc_admin.py; do
  [ -f "$BE/$f" ] || die "the new code is not here ($f): run 'sudo -u deploy git pull --ff-only' first"
done
if [ -n "$(as_app git -C "$APP" status --porcelain --untracked-files=no)" ]; then
  as_app git -C "$APP" status --short --untracked-files=no
  die "the code folder has local changes (listed above); send them to the developer before continuing"
fi
ok "code at $(as_app git -C "$APP" log --oneline -1)"
REV=$(rev)
case "$REV" in
  0050|005[1-9]|006[0-9]|007[0-9]|0080) ok "database revision $REV" ;;
  *) die "unexpected database revision '$REV' (expected 0050 before this release)" ;;
esac

# ---------------------------------------------------------------------------------------------
say "2. Database backup"
mkdir -p "$BACKUPS" && chmod 700 "$BACKUPS"
DUMP="$BACKUPS/pre-control-center-$STAMP.dump"
sudo -u postgres pg_dump -Fc "$DB" > "$DUMP"
[ -s "$DUMP" ] || die "the backup is empty"
ok "backup $DUMP ($(du -h "$DUMP" | cut -f1))"

# ---------------------------------------------------------------------------------------------
say "3. Site build (the live site keeps running)"
(cd "$APP" && as_app npm ci --no-audit --no-fund --loglevel=error)
rm -rf "$APP/dist.new"
(cd "$APP" && as_app npx vite build --outDir dist.new --emptyOutDir --logLevel error)
for s in "Approval limit (USD)" "Marked as failed (returned)" "The register" "control-center"; do
  grep -rqsF "$s" "$APP"/dist.new/assets/ || die "the build does not carry the new screens ('$s' is missing)"
done
ok "site built (goes live in step 9)"

# ---------------------------------------------------------------------------------------------
say "4. Downloads folder"
install -d -o "$APP_USER" -g "$APP_USER" -m 750 "$EXPORTS"
if [ "$(env_get CC_EXPORT_DIR || true)" = "$EXPORTS" ]; then
  ok "CC_EXPORT_DIR already $EXPORTS"
else
  cp -p "$ENVF" "$ENVF.bak-$STAMP"
  sed -i '/^CC_EXPORT_DIR=/d' "$ENVF"
  chown --reference="$ENVF.bak-$STAMP" "$ENVF"; chmod --reference="$ENVF.bak-$STAMP" "$ENVF"
  end_with_newline "$ENVF"
  printf 'CC_EXPORT_DIR=%s\n' "$EXPORTS" >> "$ENVF"
  ok "CC_EXPORT_DIR=$EXPORTS (previous .env kept as .env.bak-$STAMP)"
fi

# ---------------------------------------------------------------------------------------------
say "5. Database"
(cd "$BE" && as_app "$VENV/bin/alembic" upgrade head) || die "the migrations did not run (see above)"
REV=$(rev)
[ "$REV" = 0080 ] || die "the database is at '$REV' after the upgrade (expected 0080)"
ok "database at 0080"
ok "staff roles: $(psql_db -c "SELECT count(*) FROM staff_roles"), platform admins: $(psql_db -c "SELECT count(DISTINCT user_id) FROM user_roles WHERE role='admin'")"
ok "records lists: $(psql_db -c "SELECT count(*) FROM cc_lists"), service providers: $(psql_db -c "SELECT count(*) FROM providers")"
ok "wallet rows with a source: $(psql_db -c "SELECT count(*) FROM transactions WHERE source_type IS NOT NULL") of $(psql_db -c "SELECT count(*) FROM transactions")"

# ---------------------------------------------------------------------------------------------
say "6. The API on the new code"
systemctl restart "$SERVICE"
for _ in $(seq 1 60); do
  curl -fsS -m 5 "$API_LOCAL/api/v1/properties?limit=1" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS -m 5 "$API_LOCAL/api/v1/properties?limit=1" >/dev/null || die "the API did not come back: journalctl -u $SERVICE -n 80"
ok "the API is up on the new code"

# ---------------------------------------------------------------------------------------------
say "7. Checks"
SPEC=$(curl -fsS -m 10 "$API_LOCAL/openapi.json" || true)
for r in '/api/v1/cc/me' '/api/v1/cc/exports/run' '/api/v1/cc/records/expenses' \
         '/api/v1/installments/{plan_id}/payoff'; do
  grep -qF "\"$r\"" <<<"$SPEC" || die "the route $r is missing (journalctl -u $SERVICE -n 80)"
done
ok "the new routes are there"
CODE=$(curl -s -m 10 -o /dev/null -w '%{http_code}' "$API_LOCAL/api/v1/cc/me" || true)
[ "$CODE" = 401 ] && ok "the center needs an account" || die "/api/v1/cc/me answers $CODE without an account (expected 401)"
as_app test -w "$EXPORTS" && ok "the API user can write the downloads folder" || die "$EXPORTS is not writable by $APP_USER"

# ---------------------------------------------------------------------------------------------
say "8. Scheduled job"
CRON_SECRET=$(env_get CRON_SECRET || true)
[ -n "$CRON_SECRET" ] || die "CRON_SECRET is not set in .env"
CURRENT=$(crontab -u "$APP_USER" -l 2>/dev/null || true)
if grep -q "/api/v1/cc/exports/run" <<<"$CURRENT"; then
  ok "/api/v1/cc/exports/run already scheduled"
else
  printf '%s\n%s\n' "$CURRENT" \
    "*/5 * * * * curl -fsS -m 300 -X POST -H 'X-Cron-Secret: $CRON_SECRET' $API_LOCAL/api/v1/cc/exports/run >/dev/null 2>&1" \
    | sed '/^$/d' | crontab -u "$APP_USER" -
  ok "/api/v1/cc/exports/run scheduled (every 5 minutes)"
fi
RUN=$(curl -fsS -m 300 -X POST -H "X-Cron-Secret: $CRON_SECRET" "$API_LOCAL/api/v1/cc/exports/run" || true)
[ -n "$RUN" ] && ok "first run answered" || warn "the first run did not answer: journalctl -u $SERVICE -n 80"

# ---------------------------------------------------------------------------------------------
say "9. New site live"
if [ -d "$APP/dist" ]; then
  cp -rn "$APP/dist/assets/." "$APP/dist.new/assets/" 2>/dev/null || true
  mv "$APP/dist" "$APP/dist.old-$STAMP"
fi
mv "$APP/dist.new" "$APP/dist"
ok "new site live (previous one kept as dist.old-$STAMP)"

say "Done"
echo "   The Control Center: https://capimaxpropshare.com/control-center (a platform admin sees"
echo "   every area; staff get roles in Control Center -> Staff and roles)."
echo "   A Control Center admin for someone new (asks for the password, shows nothing):"
echo "     cd $BE && sudo -u $APP_USER $VENV/bin/python scripts/provision_cc_admin.py <email> \"Name\""
echo "   Open the site in a private window, or reload once: a browser that had the site open"
echo "   picks the new version up on its next load."
