# scripts

| Script | Where it runs | What it does |
|---|---|---|
| `setup.sh` | Your Mac, once (safe to re-run) | Creates `persona/persona.md` from the template, runs `generate_secrets.sh`, fills `UID` / `GID` / `ALASKA_DATA_ROOT_DIR` (`~/Alaska/Data`) in `.env`, and creates the data folders. Warns if the data folder is somewhere iCloud may sync. |
| `generate_secrets.sh` | Called by `setup.sh` | Creates `.env` from the example if missing and fills every empty generated secret (`CREDS_KEY`, `CREDS_IV`, JWT secrets, Mongo passwords). Never overwrites a value that's set. |

Operations (restore, optional alerts) live in [`../ops/`](../ops/).
