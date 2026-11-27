# Healthchecks (optional)

[Healthchecks.io](https://healthchecks.io) alerts you when a scheduled job fails or
stops running. On a laptop that sleeps, most "stopped running" alerts are just the
Mac being shut, so this is optional. Only the digest check is worth having.

## The one check worth creating

| Check | Period | Grace | Pinged by | Env var |
|---|---|---|---|---|
| `alaska-digest` | 1 day | 2 days | the scheduler's nightly digest | `ALASKA_HC_PING_URL` in `.env` |

Create it in Healthchecks.io with **Add Check → Simple**, period 1 day, grace 2
days. Copy the ping URL (`https://hc-ping.com/<uuid>`) into `.env`, then run
`docker compose up -d scheduler`. The scheduler pings `/start`, success (with
token counts, cost and month-to-date OpenRouter spend), or `/fail` on error, so a
real failure such as a bad API key alerts at once. A long sleep only alerts after
two days.

Not recommended on a laptop:

- **`ALASKA_HC_NOW_PING_URL`.** `now` runs every 10 minutes, so this would alert
  whenever the Mac sleeps.
- **`ALASKA_HC_BACKUP_PING_URL`.** Only useful if you run `ops/backup.sh` on a
  schedule yourself.

## Testing the alert

```bash
docker compose run --rm -e ALASKA_OPENROUTER_API_KEY=sk-invalid \
  -e ALASKA_HC_PING_URL="$(grep ^ALASKA_HC_PING_URL= .env | cut -d= -f2-)" digest run
echo $?   # 1
```

`run` pings the same check, so it should turn red within a minute and notify you.
The next successful nightly digest turns it green again.
