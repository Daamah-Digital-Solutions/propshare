#!/usr/bin/env bash
# Capimax PropShare — release the staff sign-in fix (owner, 2026-12-19): a platform admin or
# staff member who signs in lands straight in the Control Center, which opens with the
# password (two-factor sign-in stays optional: an account that has it on is still asked its
# code, and the center suggests turning it on). The menu links to the Control Center, and
# staff are no longer asked for a country of residence.
#
# Run as root, AFTER pulling the code:
#   cd /opt/capimax/app && sudo -u deploy git pull --ff-only && bash backend/scripts/release_staff_sign_in.sh
#
# No database migration and no new package. What it does, in order (running it again simply
# rebuilds and swaps):
#   1. preflight: layout, clean git tree, the new code on disk
#   2. site build, beside the live one (the live site keeps running)
#   3. the API restarts on the new code
#   4. checks
#   5. new site live
#
# To make the Control Center ask for a two-factor session again: CC_REQUIRE_MFA=true in
# backend/.env, then systemctl restart capimax.
# Rollback: the previous site stays in dist.old-<stamp>; the code: git checkout of the commit
# before this one, then systemctl restart capimax.
set -Eeuo pipefail

APP=/opt/capimax/app
BE=$APP/backend
ENVF=$BE/.env
SERVICE=capimax
APP_USER=deploy
API_LOCAL=http://127.0.0.1:8000
STAMP=$(date -u +%Y%m%d-%H%M%S)

say()  { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
ok()   { printf '   \033[32mok\033[0m  %s\n' "$*"; }
warn() { printf '   \033[33m!!\033[0m  %s\n' "$*"; }
die()  { printf '\n\033[1;31mSTOPPED: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'die "line $LINENO: $BASH_COMMAND"' ERR

as_app() { sudo -u "$APP_USER" -H "$@"; }

# ---------------------------------------------------------------------------------------------
say "1. Preflight"
[ "$(id -u)" = 0 ] || die "run this as root"
[ -d "$APP/.git" ] && [ -f "$APP/package.json" ] || die "unexpected server layout"
grep -qs "cc_require_mfa" "$BE/app/core/config.py" \
  || die "the new code is not here: run 'sudo -u deploy git pull --ff-only' first"
if [ -n "$(as_app git -C "$APP" status --porcelain --untracked-files=no)" ]; then
  as_app git -C "$APP" status --short --untracked-files=no
  die "the code folder has local changes (listed above); send them to the developer before continuing"
fi
ok "code at $(as_app git -C "$APP" log --oneline -1)"
if grep -qsiE '^CC_REQUIRE_MFA=(1|true|yes)' "$ENVF"; then
  warn "CC_REQUIRE_MFA is on in .env: the Control Center will still ask for two-factor sign-in"
fi

# ---------------------------------------------------------------------------------------------
say "2. Site build (the live site keeps running)"
(cd "$APP" && as_app npm ci --no-audit --no-fund --loglevel=error)
rm -rf "$APP/dist.new"
(cd "$APP" && as_app npx vite build --outDir dist.new --emptyOutDir --logLevel error)
grep -rqsF "For extra protection, turn on two-factor sign-in" "$APP"/dist.new/assets/ \
  || die "the build does not carry the new Control Center sign-in"
ok "site built (goes live in step 5)"

# ---------------------------------------------------------------------------------------------
say "3. The API on the new code"
systemctl restart "$SERVICE"
for _ in $(seq 1 60); do
  curl -fsS -m 5 "$API_LOCAL/api/v1/properties?limit=1" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS -m 5 "$API_LOCAL/api/v1/properties?limit=1" >/dev/null || die "the API did not come back: journalctl -u $SERVICE -n 80"
ok "the API is up on the new code"

# ---------------------------------------------------------------------------------------------
say "4. Checks"
SPEC=$(curl -fsS -m 10 "$API_LOCAL/openapi.json" || true)
grep -qF '"staff"' <<<"$SPEC" || die "the account answer has no staff flag (journalctl -u $SERVICE -n 80)"
ok "the account answer says who is staff"
CODE=$(curl -s -m 10 -o /dev/null -w '%{http_code}' "$API_LOCAL/api/v1/cc/me" || true)
[ "$CODE" = 401 ] && ok "the center still needs an account" || die "/api/v1/cc/me answers $CODE without an account (expected 401)"

# ---------------------------------------------------------------------------------------------
say "5. New site live"
if [ -d "$APP/dist" ]; then
  cp -rn "$APP/dist/assets/." "$APP/dist.new/assets/" 2>/dev/null || true
  mv "$APP/dist" "$APP/dist.old-$STAMP"
fi
mv "$APP/dist.new" "$APP/dist"
ok "new site live (previous one kept as dist.old-$STAMP)"

say "Done"
echo "   Staff who sign in land in the Control Center: https://capimaxpropshare.com/control-center"
echo "   Open the site in a private window, or reload once: a browser that had the site open"
echo "   picks the new version up on its next load."
echo "   Previous site: $APP/dist.old-$STAMP"
