# Restore

Getting ALASKA back after a broken database, a lost data folder, or a new Mac.
Everything except data and secrets is in git, so this is mostly "put the data
folder and two private files back, then start".

What has to come back:

| What | Where it lives | Backed up by |
|---|---|---|
| Data: Mongo, notes, space, uploads | `~/Alaska/Data` (`ALASKA_DATA_ROOT_DIR`) | Time Machine; optional restic |
| Consistent Mongo copies | `~/Alaska/Data/backups/mongo/*.archive.gz` (daily, 14 kept) | Time Machine; optional restic |
| Your persona (git-ignored) | `persona/persona.md` in the repo folder | Time Machine; optional restic |
| Secrets | `.env`, `.env.backup` in the repo folder | Time Machine; optional restic |

Keep `CREDS_KEY` / `CREDS_IV` with the data they encrypt: restore the `.env`
that belongs to the backup, not a freshly generated one.

## A. The database is broken, everything else is fine

Restore the newest dump into a fresh Mongo data directory:

```bash
docker compose down
mv ~/Alaska/Data/mongo ~/Alaska/Data/mongo.broken-$(date +%Y%m%d)   # keep until you're sure
mkdir ~/Alaska/Data/mongo
docker compose up -d mongodb        # empty dir → the init script recreates the users
ls -t ~/Alaska/Data/backups/mongo | head -n 1      # the newest dump
docker compose exec -T mongodb sh -c \
  'mongorestore --username root --password "$MONGO_INITDB_ROOT_PASSWORD" \
     --authenticationDatabase admin --archive --gzip --drop --nsInclude "LibreChat.*"' \
  < ~/Alaska/Data/backups/mongo/<newest>.archive.gz
docker compose up -d
```

`--nsInclude "LibreChat.*"` restores the app data only. The users and roles were
already recreated, with the passwords from `.env`, by
`mongo/init/01-create-users.js`.

## B. New Mac, or the data folder is gone (Time Machine)

1. Set up the Mac: install Docker Desktop, uv and Tailscale, then clone the repo
   (README → "Setup on your Mac", part 1, step 1 only; skip `setup.sh` for now).
2. From Time Machine, restore `~/Alaska/Data`, plus `persona/persona.md`, `.env` and
   `.env.backup` into the repo folder.
3. If the new Mac's user ids differ, update `UID` / `GID` in `.env` (`id -u`,
   `id -g`). If the data folder's path changed, update `ALASKA_DATA_ROOT_DIR`.
4. Run `scripts/setup.sh`. With everything restored, it only creates any missing
   folders.
5. Run `docker compose up -d --build`. If Mongo won't start, or you don't trust
   the live files Time Machine copied, use **A** to restore from the newest dump.
6. Re-run `tailscale serve --bg 3080` on the new Mac. Its Tailscale name may
   differ: update `DOMAIN_CLIENT` / `DOMAIN_SERVER` and re-add the phone's home
   screen icon.

## C. From the optional off-site backup (restic → S3)

You need `RESTIC_PASSWORD` from your password manager (the copy inside the backup
doesn't help), and the restic IAM user's keys. If those are lost too, read them
back with `terraform -chdir=terraform output -raw restic_access_key_id` /
`restic_secret_access_key`, using your own AWS admin credentials.

```bash
cp .env.backup.example .env.backup && chmod 600 .env.backup   # fill the restic + AWS values
ops/backup.sh snapshots
RESTORE_DIR=$(mktemp -d)
docker run --rm --env-file .env.backup -v "$RESTORE_DIR:/restore" \
  restic/restic:0.18.1 restore latest --host alaska --target /restore
SNAPSHOT_DIR="$RESTORE_DIR/backup"
install -m 600 "$SNAPSHOT_DIR/config/.env" .env
install -m 600 "$SNAPSHOT_DIR/config/.env.backup" .env.backup
install -m 644 "$SNAPSHOT_DIR/config/persona/persona.md" persona/persona.md
mkdir -p ~/Alaska/Data
rsync -a "$SNAPSHOT_DIR/notes/" ~/Alaska/Data/notes/
rsync -a "$SNAPSHOT_DIR/space/" ~/Alaska/Data/space/
rsync -a "$SNAPSHOT_DIR/librechat/" ~/Alaska/Data/librechat/
```

Then set `ALASKA_DATA_ROOT_DIR`, `UID` and `GID` in `.env` for this Mac, run
`scripts/setup.sh`, and restore Mongo as in **A**, using
`$SNAPSHOT_DIR/mongo/mongo.archive.gz` as the archive. Finally, `rm -rf "$RESTORE_DIR"`: it holds
plaintext secrets.

## Check

- [ ] Sign in with the same password; 2FA still works (its secret is in Mongo).
- [ ] Old conversations are listed and open.
- [ ] The Memories panel shows your entries, and `space` matches your space
      (space-mcp rewrites it on start).
- [ ] "What did we talk about yesterday?" calls `get_day` and answers from notes.

## Rotating Mongo passwords

The init script only runs on an empty data directory, so changing a `MONGO_*`
value in `.env` alone does nothing. To rotate one:

```bash
docker compose exec mongodb mongosh -u root -p "<old root password>" --authenticationDatabase admin \
  --eval 'db.getSiblingDB("LibreChat").changeUserPassword("alaska_digest", "NEW_HEX_PW")'
# ...then update .env and `docker compose up -d`.
```

## Restore test log

Record each end-to-end restore test here (spec 12: test once, end to end).

| Date | From | Path (A/B/C) | Result | Notes |
|---|---|---|---|---|
| _not yet run_ | | | | |
