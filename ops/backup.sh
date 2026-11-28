#!/usr/bin/env bash
# Off-site backup of everything that isn't in git, to S3 via restic. The
# mongo-dump service only keeps copies on the Mac itself; this is the copy that
# survives losing the Mac. Optional, but the only off-machine backup. Run it
# whenever you like.
#
#   ops/backup.sh init           # once: create the restic repository in the bucket
#   ops/backup.sh run            # dump, back up; applies retention and prunes on Sundays
#   ops/backup.sh snapshots      # list snapshots
#   ops/backup.sh check          # verify repository integrity (reads 5% of data)
#   ops/backup.sh restore DIR    # restore the latest snapshot into DIR (ops/restore.md, B)
#
# AWS access: sign in first (`aws sso login`). The script hands restic short-lived
# credentials from that session (`aws configure export-credentials`) for this run
# only, like this account's other repos. There are no AWS keys on disk.
#
# What's backed up (spec 12): a fresh gzip mongodump archive, the notes, the space, LibreChat
# uploads, images and skills (all from ALASKA_DATA_ROOT_DIR), librechat.yaml, persona/ (incl.
# your git-ignored persona.md), .env and .env.backup. Deliberately left out of the data
# folder: mongo/ (live database files; the fresh dump replaces them), backups/mongo/ (older
# dumps; restic keeps its own history) and librechat/logs/. restic
# encrypts everything client-side, so the secrets in .env are only ever stored
# encrypted. Restore: ops/restore.md.
#
# Runs restic from its pinned image, so the Mac needs nothing but Docker.
set -euo pipefail

RESTIC_IMAGE="restic/restic:0.18.1"
AWS_REGION="eu-west-2" # must match terraform/variables.tf
PROJECT="jyjulianwong-alaska" # terraform var.project: the bucket is <account id>-$PROJECT-backups
# ~90 days of history (spec 12: lifecycle 90 days). Retention is restic's job, not
# an S3 expiry rule: expiring live objects would corrupt the repository.
KEEP=(--keep-daily 14 --keep-weekly 8 --keep-monthly 3)

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_PATH="$ROOT_DIR/.env"
BACKUP_ENV_PATH="$ROOT_DIR/.env.backup"
cd "$ROOT_DIR"

die() { echo "backup: error: $*" >&2; exit 1; }
log() { echo "backup: $(date +%Y-%m-%dT%H:%M:%S%z) $*"; }

[[ -f $ENV_PATH ]] || die "$ENV_PATH not found"
[[ -f $BACKUP_ENV_PATH ]] || die "$BACKUP_ENV_PATH not found (copy .env.backup.example)"

# Read one KEY=value without sourcing the file (LibreChat's .env has values such
# as `1000 * 60 * 15` that a shell would choke on).
env_value() { { grep -E "^$1=" "$2" || true; } | tail -n 1 | cut -d= -f2-; }

DATA_ROOT_DIR="$(env_value ALASKA_DATA_ROOT_DIR "$ENV_PATH")"
[[ -n $DATA_ROOT_DIR ]] || die "ALASKA_DATA_ROOT_DIR is not set in $ENV_PATH (scripts/setup.sh sets it)"
HC_URL="$(env_value ALASKA_HC_BACKUP_PING_URL "$BACKUP_ENV_PATH")"
REPOSITORY="$(env_value RESTIC_REPOSITORY "$BACKUP_ENV_PATH")"

# Short-lived credentials from whatever the AWS CLI is signed in as (SSO, a
# profile, ...), passed to the restic container as env vars for this run only.
command -v aws >/dev/null || die "the AWS CLI is not installed (brew install awscli)"
AWS_CREDENTIALS_ENV="$(aws configure export-credentials --format env-no-export)" \
  || die "no working AWS credentials: run \`aws sso login\` (or set AWS_PROFILE) first"
# Check them with AWS before starting restic: given rejected credentials, restic
# retries for minutes instead of failing.
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)" \
  || die "AWS rejected your credentials: run \`aws sso login\` (or set AWS_PROFILE) first"
[[ -n $REPOSITORY ]] || REPOSITORY="s3:s3.$AWS_REGION.amazonaws.com/$ACCOUNT_ID-$PROJECT-backups/restic"

hc() {
  [[ -n $HC_URL ]] || return 0
  curl -fsS -m 10 --retry 3 --data-raw "${2:-}" "${HC_URL%/}$1" >/dev/null || true
}

restic() {
  docker run --rm -i \
    --env-file "$BACKUP_ENV_PATH" \
    --env-file <(printf '%s\n' "$AWS_CREDENTIALS_ENV") \
    -e RESTIC_REPOSITORY="$REPOSITORY" \
    -e AWS_DEFAULT_REGION="$AWS_REGION" \
    --hostname alaska \
    -v alaska-restic-cache:/root/.cache/restic \
    "${RESTIC_MOUNTS[@]+"${RESTIC_MOUNTS[@]}"}" \
    "$RESTIC_IMAGE" "$@"
}

cmd_init() {
  RESTIC_MOUNTS=()
  restic init
  log "repository initialised — store RESTIC_PASSWORD in your password manager"
}

cmd_run() {
  hc /start
  STAGE_DIR="$(mktemp -d)"
  chmod 700 "$STAGE_DIR"
  # One EXIT trap covers every way out — a failed command under `set -e`, `die`,
  # or success — so a failure can never skip the /fail ping.
  trap 'rc=$?; rm -rf "$STAGE_DIR"; if [[ $rc -ne 0 ]]; then hc /fail "backup.sh exited $rc"; fi' EXIT

  log "dumping Mongo"
  # Password goes in via the container's environment, not the host's process list.
  docker compose exec -T \
    -e MONGO_PW="$(env_value MONGO_BACKUP_PASSWORD "$ENV_PATH")" \
    mongodb sh -c 'mongodump --quiet --username alaska_backup --password "$MONGO_PW" \
      --authenticationDatabase admin --archive --gzip' >"$STAGE_DIR/mongo.archive.gz"
  [[ -s $STAGE_DIR/mongo.archive.gz ]] || die "mongodump produced an empty archive"

  RESTIC_MOUNTS=(
    -v "$STAGE_DIR:/backup/mongo:ro"
    -v "$DATA_ROOT_DIR/notes:/backup/notes:ro"
    -v "$DATA_ROOT_DIR/space:/backup/space:ro"
    -v "$DATA_ROOT_DIR/librechat/uploads:/backup/librechat/uploads:ro"
    -v "$DATA_ROOT_DIR/librechat/images:/backup/librechat/images:ro"
    -v "$DATA_ROOT_DIR/librechat/skill:/backup/librechat/skill:ro"
    -v "$ROOT_DIR/librechat.yaml:/backup/config/librechat.yaml:ro"
    -v "$ROOT_DIR/persona:/backup/config/persona:ro"
    -v "$ENV_PATH:/backup/config/.env:ro"
    -v "$BACKUP_ENV_PATH:/backup/config/.env.backup:ro"
  )

  log "backing up"
  restic backup /backup --host alaska --tag nightly --one-file-system

  if [[ $(date +%u) == 7 ]]; then
    log "Sunday: applying retention and pruning"
    restic forget --host alaska --tag nightly "${KEEP[@]}" --prune
  fi

  summary="$(restic snapshots --latest 1 --compact | tail -n 3)"
  log "done"
  hc "" "$summary"
}

cmd_restore() {
  local target_dir=${1:-}
  [[ -n $target_dir ]] || die "usage: $0 restore DIR"
  mkdir -p "$target_dir"
  RESTIC_MOUNTS=(-v "$(cd "$target_dir" && pwd):/restore")
  restic restore latest --host alaska --target /restore
  log "restored into $target_dir/backup (holds plaintext secrets: delete it when done)"
}

cmd_snapshots() { RESTIC_MOUNTS=(); restic snapshots; }
cmd_check() { RESTIC_MOUNTS=(); restic check --read-data-subset=5%; }

case "${1:-}" in
  init) cmd_init ;;
  run) cmd_run ;;
  snapshots) cmd_snapshots ;;
  check) cmd_check ;;
  restore) cmd_restore "${2:-}" ;;
  *) die "usage: $0 init|run|snapshots|check|restore DIR" ;;
esac
