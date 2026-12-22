#!/usr/bin/env bash
# =============================================================================
#  Flowire EXACT local bench — entrypoint.
#
#  Reproduces deploy/versions.lock byte-for-byte:
#     frappe  16.56.0  49789a1
#     erpnext 16.55.0  8e10a34
#     crm     1.92.0   638bf3d
#     hrms    16.53.2  ba5371c
#     flowire 0.1.0    <- copied from the mounted local working tree
#
#  Idempotent: safe on every container start. The heavy setup runs ONLY on the
#  web service (RUN_SETUP=1); worker / scheduler / socketio set RUN_SETUP=0 and
#  wait on the shared bench volume.
# =============================================================================
set -Eeuo pipefail

BENCH_DIR="${BENCH_DIR:-/home/frappe/frappe-bench}"
FRAPPE_BRANCH="${FRAPPE_BRANCH:-version-16}"
FRAPPE_PYTHON="${FRAPPE_PYTHON:-3.14.8}"
FRAPPE_NODE="${FRAPPE_NODE:-v24.21.0}"
SITE_NAME="${SITE_NAME:-flowire-exact.local}"
SITE_ALIASES="${SITE_ALIASES:-}"
SITE_HOST_NAME="${SITE_HOST_NAME:-http://localhost:3011}"
ADMIN_USERNAME="${ADMIN_USERNAME:-Administrator}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-}"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@flowire-exact.local}"
DB_HOST="${DB_HOST:-db}"
DB_PORT="${DB_PORT:-3306}"
DB_ROOT_PASSWORD="${DB_ROOT_PASSWORD:-}"
SITE_DB_PASSWORD="${SITE_DB_PASSWORD:-}"
REDIS_CACHE="${REDIS_CACHE:-redis://redis-cache:6379}"
REDIS_QUEUE="${REDIS_QUEUE:-redis://redis-queue:6379}"
RUN_SETUP="${RUN_SETUP:-1}"
FLOWIRE_SRC="${FLOWIRE_SRC:-}"

C_INFO=$'\033[1;36m'; C_OK=$'\033[1;32m'; C_WARN=$'\033[1;33m'
C_ERR=$'\033[1;31m';  C_OFF=$'\033[0m'
log()  { printf '%s[exact]%s %s\n' "$C_INFO" "$C_OFF" "$*"; }
ok()   { printf '%s[exact]%s %s\n' "$C_OK"   "$C_OFF" "$*"; }
warn() { printf '%s[exact]%s %s\n' "$C_WARN" "$C_OFF" "$*"; }
die()  { printf '%s[exact] FATAL:%s %s\n' "$C_ERR" "$C_OFF" "$*" >&2; exit 1; }

# ── non-web services: just hand over ────────────────────────────────────────
if [ "$RUN_SETUP" != "1" ]; then
  cd "$BENCH_DIR"
  log "RUN_SETUP=0 — starting: $*"
  exec "$@"
fi

[ -n "$DB_ROOT_PASSWORD" ] || die "DB_ROOT_PASSWORD is empty — set it in .env"
[ -n "$ADMIN_PASSWORD" ]   || die "ADMIN_PASSWORD is empty — set it in .env"

# Exact pins (required only by the setup service)
FRAPPE_REF="${FRAPPE_REF:?FRAPPE_REF is required (see .env)}"
ERPNEXT_REF="${ERPNEXT_REF:?ERPNEXT_REF is required (see .env)}"
CRM_REF="${CRM_REF:?CRM_REF is required (see .env)}"
HRMS_REF="${HRMS_REF:?HRMS_REF is required (see .env)}"

# ── toolchain (image default: Python 3.14 / Node 24) ────────────────────────
export PYENV_ROOT="${PYENV_ROOT:-$HOME/.pyenv}"
if [ -d "$PYENV_ROOT/versions/$FRAPPE_PYTHON" ]; then
  export PYENV_VERSION="$FRAPPE_PYTHON"
  export PATH="$PYENV_ROOT/versions/$FRAPPE_PYTHON/bin:$PATH"
else
  warn "Python $FRAPPE_PYTHON not found — using $(python3 -V 2>&1)"
fi
if [ -d "$HOME/.nvm/versions/node/$FRAPPE_NODE/bin" ]; then
  export PATH="$HOME/.nvm/versions/node/$FRAPPE_NODE/bin:$PATH"
fi
export PATH="$HOME/.local/bin:$PATH"
export BENCH_DEVELOPER=1

log "toolchain → python $(python3 -V 2>&1 | sed 's/Python //')  ·  node $(node -v 2>&1)"

# ── 1. bench init (first run only) ──────────────────────────────────────────
if [ ! -d "$BENCH_DIR/apps/frappe/frappe" ]; then
  log "First run: bench init (frappe $FRAPPE_BRANCH). Builds take a while — watch: docker compose logs -f frappe"
  mkdir -p "$(dirname "$BENCH_DIR")"
  bench init --ignore-exist --skip-redis-config-generation --frappe-branch "$FRAPPE_BRANCH" "$BENCH_DIR"
  ok "bench initialised at $BENCH_DIR"
else
  log "bench already initialised — skipping init."
fi
cd "$BENCH_DIR"

# ── pin an app to an exact commit (fetch by SHA, works on shallow clones) ────
pin_ref() {  # $1=app  $2=ref
  local app="$1" ref="$2" head remote fetched
  (
    cd "apps/$app" || die "apps/$app is missing"
    fetched=0
    git cat-file -e "${ref}^{commit}" 2>/dev/null && fetched=1
    if [ "$fetched" -ne 1 ]; then
      # bench clones with the remote named 'upstream' (not 'origin') — try all
      # remotes so this works regardless of how the app was fetched.
      for remote in $(git remote); do
        if git fetch --depth 1 "$remote" "$ref" 2>/dev/null \
           || git fetch "$remote" "$ref" 2>/dev/null; then
          git cat-file -e "${ref}^{commit}" 2>/dev/null && { fetched=1; break; }
        fi
      done
    fi
    [ "$fetched" -eq 1 ] || die "cannot fetch '$app' @ $ref (remotes: $(git remote | tr '\n' ' '))"
    # -f: bench's own get-app/setup steps can modify tracked files (e.g.
    # islands/yarn.lock); discard those so the exact checkout always succeeds.
    git checkout -f --detach "$ref" >/dev/null 2>&1 || die "cannot checkout '$app' @ $ref"
    head="$(git rev-parse --short HEAD)"
    printf '%s[exact]%s   %-8s → %s\n' "$C_OK" "$C_OFF" "$app" "$head"
  )
}

# ── 2. fetch + pin every app ────────────────────────────────────────────────
pin_ref frappe "$FRAPPE_REF"

fetch_and_pin() {  # $1=app  $2=branch  $3=ref
  local app="$1" branch="$2" ref="$3"
  if [ -d "apps/$app" ]; then
    log "app '$app' already present — re-pinning."
  else
    log "Fetching '$app' (branch $branch)…"
    bench get-app --branch "$branch" "$app"
  fi
  pin_ref "$app" "$ref"
}
fetch_and_pin erpnext version-16 "$ERPNEXT_REF"
fetch_and_pin hrms    version-16 "$HRMS_REF"
fetch_and_pin crm     main       "$CRM_REF"

# ── 3. flowire — copy the LOCAL WORKING TREE (uncommitted code included) ─────
if [ -n "$FLOWIRE_SRC" ] && [ -d "$FLOWIRE_SRC" ]; then
  log "Syncing flowire working tree from $FLOWIRE_SRC (excluding .git/.venv/docs…)"
  mkdir -p apps/flowire
  tar -C "$FLOWIRE_SRC" \
      --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc' \
      --exclude=.ruff_cache --exclude=.pytest_cache --exclude=node_modules \
      --exclude=docs --exclude=attachments --exclude=deploy --exclude=.asterxa \
      -cf - . | tar -C apps/flowire -xf -
  [ -f apps/flowire/pyproject.toml ] || die "flowire source not found at '$FLOWIRE_SRC' — set FLOWIRE_SRC_DIR to your repo root (the folder with flowire/ + pyproject.toml)"
  ok "flowire source synced."
else
  [ -d apps/flowire ] || die "FLOWIRE_SRC not mounted and apps/flowire is missing"
  warn "FLOWIRE_SRC not set — using existing apps/flowire."
fi

# bench reads every app under apps/ with GitPython; the copied working tree has
# no .git, so give it a throwaway repo to avoid InvalidGitRepositoryError.
(
  cd apps/flowire || exit 0
  [ -d .git ] || git init -q -b main
  git add -A
  git -c user.name=flowire -c user.email=dev@flowire.local \
      commit -q --allow-empty -m "local working tree snapshot" >/dev/null 2>&1
) || warn "could not init git repo in apps/flowire (continuing)"

# register flowire in the bench app list (bench get-app would have done this)
# (re)build sites/apps.txt deterministically from the app dirs present — this
# fixes duplicate entries and the classic "hrmsflowire" corruption that happens
# when the file lacks a trailing newline and gets a name appended. frappe first.
: > sites/apps.txt
echo "frappe" >> sites/apps.txt
for d in apps/*/; do
  a="$(basename "$d")"
  [ "$a" = "frappe" ] && continue
  { [ -f "$d/pyproject.toml" ] || [ -f "$d/setup.py" ]; } && echo "$a" >> sites/apps.txt
done
log "apps.txt -> $(tr '\n' ' ' < sites/apps.txt)"
# editable install so `import flowire` works even on a first run
"$BENCH_DIR/env/bin/pip" install --quiet -e ./apps/flowire \
  || die "pip install -e ./apps/flowire failed (check pyproject.toml)"

# ── 4. global config: MariaDB + Redis ───────────────────────────────────────
log "Wiring common_site_config (db + redis + socketio)…"
bench set-config -g db_host        "$DB_HOST"       >/dev/null
bench set-config -g db_port        "$DB_PORT"       >/dev/null
bench set-config -g redis_cache    "$REDIS_CACHE"   >/dev/null
bench set-config -g redis_queue    "$REDIS_QUEUE"   >/dev/null
bench set-config -g redis_socketio "$REDIS_QUEUE"   >/dev/null
bench set-config -g socketio_port  9000             >/dev/null
bench set-config -g default_site   "$SITE_NAME"     >/dev/null
bench set-config -g developer_mode 1                >/dev/null

# ── 5. install python/node deps for the PINNED commits ──────────────────────
log "bench setup requirements (pinned commits)…"
bench setup requirements

# ── 6. site ─────────────────────────────────────────────────────────────────
if [ -d "sites/$SITE_NAME" ] && bench --site "$SITE_NAME" list-apps >/dev/null 2>&1; then
  log "site '$SITE_NAME' exists and is healthy — skipping creation."
else
  if [ -d "sites/$SITE_NAME" ]; then
    warn "site '$SITE_NAME' present but not usable — dropping and recreating."
    bench drop-site "$SITE_NAME" --no-backup --force \
      --mariadb-root-password "$DB_ROOT_PASSWORD" >/dev/null 2>&1 || true
  fi
  log "Creating site '$SITE_NAME'…"
  db_args=()
  [ -n "$SITE_DB_PASSWORD" ] && db_args=(--db-password "$SITE_DB_PASSWORD")
  bench new-site "$SITE_NAME" \
    --db-host "$DB_HOST" \
    --db-port "$DB_PORT" \
    --mariadb-user-host-login-scope='%' \
    --mariadb-root-password "$DB_ROOT_PASSWORD" \
    --admin-password "$ADMIN_PASSWORD" \
    ${db_args[@]+"${db_args[@]}"}
  ok "site '$SITE_NAME' created."
fi
bench use "$SITE_NAME" >/dev/null
bench --site "$SITE_NAME" set-config host_name "$SITE_HOST_NAME" >/dev/null 2>&1 || true

# ── 7. install all five apps (order: erpnext, hrms, crm, then flowire) ──────
for app in erpnext hrms crm flowire; do
  if bench --site "$SITE_NAME" list-apps 2>/dev/null | awk '{print $1}' | grep -qx "$app"; then
    log "app '$app' already installed — skipping."
  else
    log "Installing '$app' on '$SITE_NAME'…"
    bench --site "$SITE_NAME" install-app "$app"
    ok "'$app' installed."
  fi
done

# ── 8. build assets (frappe was re-pinned, so rebuild everything) ───────────
log "bench build (all apps)…"
bench build

# ── 9. host aliases (site resolves by Host header; no hosts-file edits) ─────
if [ -n "$SITE_ALIASES" ]; then
  IFS=',' read -ra _aliases <<< "$SITE_ALIASES"
  for a in "${_aliases[@]}"; do
    a="$(printf '%s' "$a" | tr -d '[:space:]')"
    [ -z "$a" ] && continue
    [ "$a" = "$SITE_NAME" ] && continue
    if [ ! -e "sites/$a" ]; then
      rm -f "sites/$a"
      ln -sfn "$SITE_NAME" "sites/$a" && log "host alias: sites/$a → $SITE_NAME"
    fi
  done
fi

# ── 10. extra System-Manager login (only if username was changed) ───────────
if [ "$ADMIN_USERNAME" != "Administrator" ] && [ -x "$BENCH_DIR/env/bin/python" ]; then
  log "Ensuring System Manager '$ADMIN_USERNAME' exists…"
  "$BENCH_DIR/env/bin/python" - "$SITE_NAME" "$ADMIN_USERNAME" "$ADMIN_PASSWORD" "$ADMIN_EMAIL" "$BENCH_DIR/sites" <<'PYEOF' || warn "could not create '$ADMIN_USERNAME' — continuing."
import sys, frappe
site, username, password, email, sites_path = sys.argv[1:6]
frappe.init(site=site, sites_path=sites_path); frappe.connect(); frappe.set_user("Administrator")
if frappe.db.exists("User", {"username": username}) or frappe.db.exists("User", email):
    print(f"[exact] user '{username}' already present")
else:
    doc = frappe.get_doc({"doctype": "User", "email": email, "first_name": username,
        "username": username, "enabled": 1, "send_welcome_email": 0,
        "new_password": password, "roles": [{"role": "System Manager"}]})
    doc.flags.ignore_permissions = True; doc.insert(); frappe.db.commit()
    print(f"[exact] created System Manager '{username}' <{email}>")
frappe.destroy()
PYEOF
fi

ok "setup complete — site '$SITE_NAME' ready."
log "versions: $(bench version 2>/dev/null | tr '\n' ' ')"
log "starting: $*"
exec "$@"
