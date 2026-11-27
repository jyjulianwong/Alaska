# scripts

| Script | Where it runs | What it does |
|---|---|---|
| `setup.sh` | Your Mac, once (safe to re-run) | Creates `persona/persona.md` from the template, runs `generate_secrets.sh`, fills `UID` / `GID` / `ALASKA_DATA_ROOT_DIR` (`~/Alaska/Data`) in `.env`, and creates the data folders. Warns if the data folder is somewhere iCloud may sync. |
| `generate_secrets.sh` | Called by `setup.sh` | Creates `.env` / `.env.backup` from the examples if missing and fills every empty generated secret (`CREDS_KEY`, `CREDS_IV`, JWT secrets, Mongo passwords, `RESTIC_PASSWORD`). Never overwrites a value that's set. |
| `bootstrap.sh` | Optional, once, with AWS admin credentials (off-site backups only) | Applies `terraform/bootstrap` (state bucket, lock table, GitHub Actions OIDC role), moves its state into S3, sets the repo's Actions secrets. Adapted from Market-Regime-Detector's. |

Operations (restore, optional off-site backup, optional alerts) live in [`../ops/`](../ops/).

## Terraform

### Local state files left by `bootstrap.sh`

`bootstrap.sh` keeps the bootstrap's Terraform state in the S3 state bucket
(`bootstrap/terraform.tfstate`). If `terraform/bootstrap` already has a local
`terraform.tfstate` when it runs, the script never applies that file to the wrong
account:

- **`stale-<timestamp>.tfstate`**: state for a different AWS account than the one
  you're signed in to, or a file with no resources. It's renamed and left alone.
- **`migrated-<timestamp>.tfstate`** and **`migrated-<timestamp>.backup.tfstate`**:
  state for this account, after the script has moved it into S3. Terraform empties
  the local file once the move is done; the script renames it and Terraform's
  backup so the next run doesn't mistake them for state still waiting to move.

Both end in `.tfstate`, so `.gitignore` keeps them out of git. Delete the
`migrated-` files whenever you like; treat a `stale-` file as a credential
(Terraform keeps some secrets, such as IAM access keys, in state in plain text).
