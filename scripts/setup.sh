#!/usr/bin/env bash
# One-time (and safe to re-run) local setup on the Mac that hosts ALASKA:
#   1. persona/persona.md from the template, if you don't have one yet
#   2. .env and .env.backup, with every generated secret filled (generate_secrets.sh)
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
if [[ -f persona/persona.md ]]; then
  echo "  persona/persona.md exists (yours, git-ignored); left alone"
else
  cp persona/persona-template.md persona/persona.md
  echo "  created persona/persona.md from the template; edit it to make it yours"
fi

echo
scripts/generate_secrets.sh

echo
echo "==> Host settings in .env"
set_if_empty .env UID "$(id -u)"
set_if_empty .env GID "$(id -g)"
set_if_empty .env ALASKA_DATA_ROOT_DIR "$DEFAULT_DATA_ROOT_DIR"

DATA_ROOT_DIR="$(grep -E '^ALASKA_DATA_ROOT_DIR=' .env | tail -n 1 | cut -d= -f2-)"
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
for dir in mongo space notes/daily notes/weekly backups/mongo \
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
  1. Edit persona/persona.md (voice, Home:, default space).
  2. In .env set OPENROUTER_KEY, ALASKA_OPENROUTER_API_KEY and ALASKA_OWNER_EMAIL
     (and DOMAIN_CLIENT / DOMAIN_SERVER once Tailscale gives you a URL).
  3. docker compose up -d --build
EOF
