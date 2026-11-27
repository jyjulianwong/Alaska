#!/usr/bin/env bash
# Fill every empty generated secret in .env (and RESTIC_PASSWORD in .env.backup).
# Never overwrites a value that's already set — safe to re-run.
#
# Usage: scripts/generate_secrets.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_PATH="$ROOT_DIR/.env"
BACKUP_ENV_PATH="$ROOT_DIR/.env.backup"

[[ -f $ENV_PATH ]] || cp "$ROOT_DIR/.env.example" "$ENV_PATH"
[[ -f $BACKUP_ENV_PATH ]] || cp "$ROOT_DIR/.env.backup.example" "$BACKUP_ENV_PATH"
chmod 600 "$ENV_PATH" "$BACKUP_ENV_PATH"

# fill PATH KEY BYTES: sets KEY to BYTES random bytes, hex-encoded, if KEY is empty.
fill() {
  local path=$1 key=$2 bytes=$3 value tmp_path
  if grep -qE "^${key}=.+" "$path"; then
    echo "  $key already set"
    return
  fi
  value="$(openssl rand -hex "$bytes")"
  tmp_path="$(mktemp)"
  # Rewrite via awk: portable across GNU and BSD (no sed -i differences).
  awk -v k="$key" -v v="$value" 'BEGIN { done = 0 }
    $0 ~ "^"k"=" && !done { print k"="v; done = 1; next } { print }
    END { if (!done) print k"="v }' "$path" >"$tmp_path"
  cat "$tmp_path" >"$path" && rm -f "$tmp_path"
  echo "  $key generated"
}

echo "==> $ENV_PATH"
fill "$ENV_PATH" CREDS_KEY 32         # LibreChat: 32-byte key (64 hex chars)
fill "$ENV_PATH" CREDS_IV 16          # LibreChat: 16-byte IV (32 hex chars)
fill "$ENV_PATH" JWT_SECRET 32
fill "$ENV_PATH" JWT_REFRESH_SECRET 32
fill "$ENV_PATH" MONGO_ROOT_PASSWORD 24
fill "$ENV_PATH" MONGO_LIBRECHAT_PASSWORD 24
fill "$ENV_PATH" MONGO_DIGEST_PASSWORD 24
fill "$ENV_PATH" MONGO_SPACE_PASSWORD 24
fill "$ENV_PATH" MONGO_BACKUP_PASSWORD 24

echo "==> $BACKUP_ENV_PATH"
fill "$BACKUP_ENV_PATH" RESTIC_PASSWORD 32

echo
echo "Done. Store RESTIC_PASSWORD in your password manager now — restores need it."
echo "Still to fill by hand: OPENROUTER_KEY, ALASKA_OPENROUTER_API_KEY, ALASKA_OWNER_EMAIL,"
echo "DOMAIN_CLIENT/DOMAIN_SERVER, healthcheck URLs, and the AWS keys in .env.backup."
