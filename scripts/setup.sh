#!/usr/bin/env bash
# One-time (and safe to re-run) local setup on the Mac that hosts ALASKA:
#   1. persona/<ALASKA_AGENT_OWNER_EMAIL>.md from the template, if you don't have
#      one yet and that email is already set in .env (each later user does the
#      same for themselves by hand: README → "Adding another user")
#   2. .env, with every generated secret filled (generate_secrets.sh)
#   3. UID, GID and ALASKA_DATA_ROOT_DIR in .env, if empty
#   4. the data folders
# Never overwrites anything that's already set or already exists.
#
# Usage: scripts/setup.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"
DEFAULT_DATA_ROOT_DIR="$HOME/Alaska/Data"

# set_if_empty PATH KEY VALUE: sets KEY=VALUE when KEY is missing or empty.
set_if_empty() {
  local path=$1 key=$2 value=$3 tmp_path
  if grep -qE "^${key}=.+" "$path"; then
    echo "  $key already set"
    return
  fi
  tmp_path="$(mktemp)"
  awk -v k="$key" -v v="$value" 'BEGIN { done = 0 }
    $0 ~ "^"k"=" && !done { print k"="v; done = 1; next } { print }
    END { if (!done) print k"="v }' "$path" >"$tmp_path"
  cat "$tmp_path" >"$path" && rm -f "$tmp_path"
  echo "  $key=$value"
}

echo "==> Persona"
OWNER_EMAIL=""
if [[ -f .env ]]; then
  # `|| true`: grep finding no match (the common case: first run, before this is
  # set) exits 1, which under `pipefail` would kill this script right here via
  # `set -e` — silently. The actual "not set yet" handling is below.
  OWNER_EMAIL="$(grep -E '^ALASKA_AGENT_OWNER_EMAIL=.+' .env | tail -n 1 | cut -d= -f2- || true)"
fi
if [[ -z "$OWNER_EMAIL" ]]; then
  echo "  ALASKA_AGENT_OWNER_EMAIL isn't set in .env yet; skipping for now."
  echo "  Set it, then re-run scripts/setup.sh to create persona/<your-email>.md."
elif [[ -f "persona/$OWNER_EMAIL.md" ]]; then
  echo "  persona/$OWNER_EMAIL.md exists (yours, git-ignored); left alone"
else
  cp persona/persona-template.md "persona/$OWNER_EMAIL.md"
  echo "  created persona/$OWNER_EMAIL.md from the template; edit it to make it yours"
fi

echo
scripts/generate_secrets.sh

echo
echo "==> Host settings in .env"
set_if_empty .env UID "$(id -u)"
set_if_empty .env GID "$(id -g)"
set_if_empty .env ALASKA_DATA_ROOT_DIR "$DEFAULT_DATA_ROOT_DIR"

DATA_ROOT_DIR="$(grep -E '^ALASKA_DATA_ROOT_DIR=' .env | tail -n 1 | cut -d= -f2- || true)"
case "$DATA_ROOT_DIR" in
  "$HOME/Desktop"* | "$HOME/Documents"* | *"Mobile Documents"* | *iCloud*)
    echo
    echo "  WARNING: $DATA_ROOT_DIR may be synced by iCloud Drive (Desktop & Documents)."
    echo "  A live database in a synced folder gets corrupted. Use a folder outside"
    echo "  Desktop/Documents (the default is $DEFAULT_DATA_ROOT_DIR)."
    ;;
esac

echo
echo "==> Data folders in $DATA_ROOT_DIR"
# notes/ and space/ are just created empty here: each user's own subdirectory
# (notes/<email>, space/<email>) is created on their first digest/space change.
for dir in mongo space notes backups/mongo \
  librechat/images librechat/uploads librechat/logs librechat/skill; do
  mkdir -p "$DATA_ROOT_DIR/$dir"
done
echo "  ready"

# TODO: LibreChat#4891 workaround. Remove this block once LibreChat pads its
# composer for the iOS bottom safe area (see TODO.md → "Reporting it upstream").
# docker-compose.override.yml mounts ops/librechat-overrides/index.html; if it
# didn't exist, Docker would create a directory there and LibreChat wouldn't start.
echo
echo "==> LibreChat page patch (iOS home-screen composer)"
if [[ -f ops/librechat-overrides/index.html ]]; then
  echo "  ops/librechat-overrides/index.html exists; re-run scripts/patch_librechat_index.sh after LibreChat upgrades"
elif docker info >/dev/null 2>&1; then
  scripts/patch_librechat_index.sh | sed 's/^/  /'
else
  echo "  WARNING: Docker isn't running. Start Docker Desktop, then run"
  echo "  scripts/patch_librechat_index.sh before docker compose up."
fi

cat <<EOF

Next:
  1. In .env set OPENROUTER_KEY, ALASKA_OPENROUTER_API_KEY and ALASKA_AGENT_OWNER_EMAIL
     (and DOMAIN_CLIENT / DOMAIN_SERVER once Tailscale gives you a URL), then
     re-run scripts/setup.sh if persona/<your-email>.md wasn't created above.
  2. Edit persona/<your-email>.md (voice, Home:, default space).
  3. docker compose up -d --build
  4. Register with ALASKA_AGENT_OWNER_EMAIL, create your Agent in the LibreChat UI
     with that file's contents as its Instructions. README → "Adding another
     user" covers giving someone else their own ALASKA.
EOF
