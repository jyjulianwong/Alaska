# ALASKA

**A**wkward, **L**azy, **A**ntisocial, **S**uspicious, **K**inda-meh **A**ssistant.

A single-user personal assistant that feels like texting one consistent character:
a fixed persona, long-term memory you can edit, recall of yesterday and last week,
sensible handling of very long chats, web search, image understanding, awareness
of its local time and weather, and a home of its own: a space it lives in, which
you can change as you chat. It runs in Docker on your MacBook and is reachable from
your phone only over your Tailscale tailnet, and only while the Mac is awake.
Nothing is exposed to the public internet.

It's mostly configuration. [LibreChat](https://www.librechat.ai) does the chat,
agents, memory and summarisation; [OpenRouter](https://openrouter.ai) supplies the
models. The custom code is limited to: three small MCP servers (diary notes; local
time and weather; the assistant's space), a nightly digest job, and the backup
scripts.

> Built from the spec in [`docs/SPEC.md`](docs/SPEC.md); every deviation from it, and
> why, is in [`CHANGELOG.md`](CHANGELOG.md). Code-level detail is in
> [`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## Architecture

```mermaid
flowchart TB
    subgraph devices["Your devices (Tailscale app)"]
        direction LR
        PHONE["Phone (PWA)"]
    end

    subgraph host["Your MacBook (awake, logged in): Docker Desktop + Tailscale app"]
        TS["tailscale serve<br/>https://&lt;mac&gt;.&lt;tailnet&gt;.ts.net → 127.0.0.1:3080"]

        subgraph compose["Docker Compose (restart: unless-stopped)"]
            API["api: LibreChat v0.8.9<br/>agent · memory · summarisation<br/>web search · image upload"]
            MCP["notes-mcp<br/>custom · read-only"]
            CTX["context-mcp<br/>custom · time + weather"]
            SPACE["space-mcp<br/>custom · its surroundings"]
            MONGO[("mongodb 8.0<br/>auth on")]
            SCHED["scheduler<br/>now every 10 min<br/>nightly digest + catch-up"]
            DUMP["mongo-dump<br/>daily, keeps 14"]
        end

        DATA[("~/Alaska/Data<br/>mongo · notes · space<br/>librechat · backups/mongo")]
        TM["Time Machine<br/>(optional: restic → S3)"]
    end

    subgraph cloud["Outbound only"]
        direction LR
        OR["OpenRouter<br/>models"]
        WEB["Keenable<br/>web search"]
        METEO["Open-Meteo<br/>weather"]
    end

    PHONE -- WireGuard --> TS --> API
    API -- MCP --> MCP & CTX & SPACE
    API --> MONGO
    SPACE -- "space memory" --> MONGO
    SCHED --> MONGO
    DUMP --> MONGO
    API --> OR & WEB
    CTX --> METEO
    SCHED --> OR & METEO
    MONGO & MCP & SPACE & SCHED & DUMP --- DATA
    DATA -.-> TM
```

The same in plain text, for terminals:

```
Phone (Tailscale app, PWA)
        │ WireGuard tunnel (tailnet only, no port forwarding, no Funnel)
        ▼
Your MacBook (awake and logged in)
 ├─ Tailscale app: tailscale serve → https://<mac>.<tailnet>.ts.net → 127.0.0.1:3080
 ├─ Docker Desktop (starts at login; containers restart: unless-stopped)
 │   ├─ api          LibreChat  — internal + egress, port 127.0.0.1:3080 only
 │   ├─ mongodb      auth on    — internal only (no route out, not published)
 │   ├─ notes-mcp    custom     — internal only, notes read-only
 │   ├─ context-mcp  custom     — local time + weather, internal + egress, no data
 │   ├─ space-mcp    custom     — the assistant's surroundings, internal only
 │   ├─ scheduler    custom     — `now` every 10 min; nightly digest, catches up after sleep
 │   └─ mongo-dump   mongo      — daily dump into the data folder, keeps 14
 ├─ ~/Alaska/Data/{mongo,notes,space,librechat,backups/mongo}   data, outside git and iCloud
 ├─ backups: Time Machine covers ~/Alaska/Data (incl. the dumps); restic → S3 optional
 └─ outbound only → OpenRouter, Keenable (search), Open-Meteo (weather)
```

**Sleep matters.** While the Mac is asleep, shut, or off, nothing runs and your phone
can't reach ALASKA. When it wakes, the scheduler catches up: `now` within a minute,
and any missed nightly digests.

### Where memory lives

ALASKA's memory is four layers with different lifetimes. The chat is working memory;
the notes and memory entries are the source of truth.

| Layer | What it holds | Written by | Read by | Lifetime |
|---|---|---|---|---|
| **Chat context** | The current conversation | You and ALASKA | The model, every turn | One chat |
| **Summary checkpoint** | Decisions, commitments, open loops, facts from earlier in a long chat | LibreChat summarisation (at ~45k tokens; last 20 turns kept verbatim) | The model, in place of old turns | One chat |
| **Memory entries** | `profile`, `preferences`, `people`, `projects`, `routines` | LibreChat's memory agent, and you in the UI | Injected at the start of every request (≤ 2,000 tokens) | Until you edit them |
| ↳ job-owned keys | `yesterday` (≤150 words), `this_week` (≤200 words), each prefixed with its dates | The scheduler's nightly digest | Injected the same way | Rewritten nightly |
| ↳ `now` | Local date, time, part of day and weather at home (~115 tokens) | The scheduler, every 10 min (and within a minute of waking) | Injected the same way, so it's in **every** chat by default | Rewritten every 10 min |
| ↳ `space` | The assistant's surroundings and its state in them, as attributes (≤ 2,000 chars) | space-mcp, **immediately** on every change (by you, or by ALASKA acting in its space) | Injected the same way, so every chat knows where it is | Until changed or reset; starts as the persona's default |
| **Diary notes** | `daily/YYYY-MM-DD.md`, `weekly/YYYY-Www.md`, `inbox.md` | The nightly digest job | ALASKA, via the notes MCP tools, on demand | Forever (backed up) |

Durable facts the digest spots go to `inbox.md`, **not** into memory. You approve
them (spec 7.4: no auto-writing durable facts in v1). Ask ALASKA "anything in the
inbox?" and tell it which to remember.

### The nightly job

```mermaid
sequenceDiagram
    autonumber
    participant S as scheduler (after 03:00, or on wake)
    participant D as digest
    participant M as MongoDB
    participant OR as OpenRouter
    participant N as ~/Alaska/Data/notes
    participant HC as Healthchecks.io (optional)

    S->>D: for each day not yet digested (≤ 7 back), then refresh memory
    D->>HC: /start (optional)
    D->>M: yesterday's messages (00:00–24:00 Europe/London), minus temporary chats
    alt no messages
        D-->>D: log and skip the daily note
    else
        D->>OR: daily_digest prompt + transcript
        D->>N: daily/YYYY-MM-DD.md (overwrites, so re-runs are safe)
        D->>N: append "New facts" to inbox.md
    end
    opt yesterday was a Sunday
        D->>OR: weekly_rollup prompt + that ISO week's dailies
        D->>N: weekly/YYYY-Www.md
    end
    D->>OR: memory_refresh prompt (two calls: 150 and 200 words)
    D->>M: upsert memoryentries: yesterday, this_week
    D->>HC: success, with tokens, cost and month-to-date spend (or /fail)
```

---

## Repository layout

```
.
├── docker-compose.yml            # LibreChat v0.8.9's official file, VERBATIM — do not edit
├── docker-compose.override.yml   # every ALASKA change: pins, ports, auth, networks, our services
├── librechat.yaml                # endpoints, agent spec, memory, summarisation, MCP, web search
├── .env.example                  # → .env (mode 600, never committed)
├── .env.backup.example           # → .env.backup (restic + AWS keys, kept out of LibreChat's env)
├── persona/
│   ├── persona-template.md       # committed, public-safe template of the agent's instructions
│   └── persona.md                # YOUR copy: git-ignored, private, read by the services
├── src/alaska/
│   ├── common/                   # settings, JSON logging, date/week/path rules, healthchecks
│   ├── notes_mcp/                # notes MCP server (notes.py logic, server.py wiring)
│   ├── context/                  # library: geocoding, clock, weather, home, the `now` entry
│   ├── context_mcp/              # time + weather MCP server
│   ├── space/                    # library: the space tree, persona default, persistent store
│   ├── space_mcp/                # space MCP server (get/update/reset/history)
│   ├── librechat/                # db.py: ALL LibreChat schema knowledge + memory writes
│   └── digest/                   # digest + scheduler: pipeline.py, scheduler.py, openrouter.py,
│       └── prompts/              #   CLI (__main__.py); daily_digest, weekly_rollup, memory_refresh
├── docker/                       # one Dockerfile per image: notes-mcp, context-mcp,
│                                 #   space-mcp, digest (also runs the scheduler)
├── mongo/init/                   # first-start Mongo users (least privilege per client)
├── ops/                          # restore.md, backup.sh (optional off-site), healthchecks.md,
│                                 #   tailscale-acl.hujson (optional)
├── terraform/                    # S3 backup bucket + restic IAM user
│   └── bootstrap/                #   state bucket, lock table, CI OIDC role (scripts/bootstrap.sh)
├── scripts/                      # setup.sh (one-time local setup), generate_secrets.sh,
│                                 #   bootstrap.sh (optional, AWS)
├── tests/                        # pytest, with fixture notes
└── .github/workflows/            # ci.yml (secret scan), deploy-terraform.yml
```

---

## Models

Chosen from OpenRouter's live model list on 2026-11-27. Change them in
`librechat.yaml` (chat, memory, summary) and `ALASKA_DIGEST_MODEL` (digest).

| Role | Model | $/M tokens in · out | Why |
|---|---|---|---|
| **CHAT_MODEL** | `google/gemini-3.8-flash` | 0.83 · 4.13 | Strong, fast and multimodal: text, image, file, audio **and video** input, tool calling, 1M context. A Gemini model, as the spec prefers for phase-2 video. Gemini also caches repeated prompt prefixes implicitly, which suits the stable persona-plus-memory prefix. |
| **MEMORY_MODEL** | `anthropic/claude-haiku-5.5` | 0.10 · 0.50 | Cheap, fast, and reliable at tool calls. The memory agent works entirely by calling `set_memory` / `delete_memory`. Also used for chat titles and summarisation. |
| **DIGEST_MODEL** | `anthropic/claude-haiku-5.5` | 0.10 · 0.50 | Cheap, with a 1M context, and good at "summarise only what's there". The same model as memory, so your private transcripts go to as few providers as possible. (`deepseek/deepseek-v4.1-flash` is marginally cheaper but would add another provider.) |
| *Fallback* | `anthropic/claude-sonnet-5.5` | 2.00 · 10.00 | Listed in the endpoint so you can switch the agent to it for hard reasoning. |
| *Alternative* | `x-ai/grok-4.20` | 1.25 · 2.50 | Added at your request. Text, image and file input, tool calling, 2M context. Pick it in the model picker or the Agent Builder. |

**Rough cost:** the digest is well under $0.10/month. Chat depends on usage: on the
order of $5–15/month for daily phone use with summarisation keeping contexts
small. **Set a monthly limit on both OpenRouter keys** (spec 13). The digest logs
month-to-date spend on every run.

---

## Prerequisites

- **A Mac** with [Docker Desktop](https://www.docker.com/products/docker-desktop/)
  (its Compose is ≥ 2.24.4, needed for `!override` in the override file) and
  [uv](https://docs.astral.sh/uv/). Give Docker Desktop at least 4 GB of memory
  (*Settings → Resources*).
- **The [Tailscale](https://tailscale.com/download/mac) app** on the Mac and your
  phone, signed in to the same account.
- **Two OpenRouter API keys**, each with a monthly credit limit: one for LibreChat,
  one for the digest.
- Optional: an AWS account (off-site backups), a Healthchecks.io account.

---

## Local development

```bash
uv sync --all-extras                 # install everything
uv run pre-commit install            # lint, format and lock on every commit
uv run pytest                        # tests, with coverage
uv run ruff check . && uv run ruff format .
uv run mypy                          # strict, over src/ tests/ scripts/
uv run pre-commit run --all-files    # everything pre-commit enforces
```

Lint, types and tests are enforced by pre-commit, not CI (the same convention as
this account's other repos).

**Run a single component outside Docker:**

```bash
ALASKA_NOTES_DIR=tests/fixtures/notes ALASKA_NOTES_MCP_HOST=127.0.0.1 uv run alaska-notes-mcp
# → MCP at http://127.0.0.1:8000/mcp, health at /health
# Try it: npx @modelcontextprotocol/inspector → connect to that URL (streamable HTTP)

ALASKA_CONTEXT_MCP_HOST=127.0.0.1 uv run alaska-context-mcp
# → MCP at http://127.0.0.1:8001/mcp (calls Open-Meteo live)

ALASKA_SPACE_MCP_HOST=127.0.0.1 ALASKA_SPACE_DIR=/tmp/alaska-space uv run alaska-space-mcp
# → MCP at http://127.0.0.1:8002/mcp (no memory sync without ALASKA_OWNER_EMAIL)

uv run alaska-digest --help
```

---

## Setup on your Mac

Everything runs from the repo folder. Each part ends with what to check.

### 1. Install and configure

1. Install Docker Desktop and leave *Settings → General → Start Docker Desktop
   when you sign in* on. Install uv.
2. Run the one-time setup. It's safe to re-run, and never overwrites anything:
   ```bash
   scripts/setup.sh
   ```
   It creates your private `persona/persona.md` from the template, creates `.env`
   and `.env.backup` with every secret generated, fills `UID`, `GID` and
   `ALASKA_DATA_ROOT_DIR=~/Alaska/Data`, and creates the data folders. The data lives
   **outside** the repo and out of Desktop/Documents, because iCloud Drive may sync
   those, and syncing a live database corrupts it.
3. Edit `persona/persona.md`: the voice, `Home: **City, Country**` under "Where
   you are", and the default space under "# Your space". Then run `uv run pytest -q`
   to check your Home line and space YAML parse.
4. In `.env`, set `OPENROUTER_KEY` (chat key), `ALASKA_OPENROUTER_API_KEY` (digest
   key) and `ALASKA_OWNER_EMAIL` (the email you'll register with).

### 2. Start it and create your account

1. Start the stack:
   ```bash
   docker compose up -d --build
   docker compose ps          # all healthy after a minute or two
   docker compose logs api | grep -iE "error|invalid|unrecognized"   # expect nothing
   ```
   If `space-mcp` keeps restarting, `docker compose logs space-mcp` says what's
   wrong with the persona.
2. Open <http://localhost:3080> and **register**, using the email from `.env` and a
   strong, unique password.
3. Close registration: set `ALLOW_REGISTRATION=false` in `.env`, then run
   `docker compose restart api space-mcp`. Check the sign-up link has gone.
   LibreChat reads `.env` only at startup; restarting space-mcp makes it write the
   `space` memory entry now that your account exists.
4. Enable 2FA under *Settings → Account → Two-factor authentication*, and save
   the backup codes.

### 3. Create the ALASKA agent

1. Open the Agent Builder in the side panel and create:
   - **Name:** `ALASKA`
   - **Model:** provider `OpenRouter`, model `google/gemini-3.8-flash`
   - **Instructions:** everything in your `persona/persona.md` (not the template)
     below the `---` line
   - **Model parameters:** *Max context tokens* = `75000`. This drives the
     summarisation trigger.
   - **Capabilities:** *Web Search* on, file upload on.
   - **MCP tools:** **ALASKA notes** (5), **ALASKA context** (2) and **ALASKA space**
     (4), all of their tools.
2. Save, then copy the agent's id (`agent_…`). In `librechat.yaml`, **uncomment
   the `modelSpecs:` block** and replace `agent_PASTE_YOUR_ID_HERE` with the id.
   Run `docker compose restart api`, reload the page, and commit the change. (The
   block ships commented out: a default spec pointing at an agent that doesn't
   exist breaks every new chat with "Unable to load this chat's model or agent".)
3. Within ten minutes the scheduler writes `now`. Check the **Memories** panel
   shows `now` and `space`.

**Check:**
- A new chat opens as *ALASKA*, in the persona's voice.
- It describes an uploaded photo.
- "What's the latest on <news>?" comes back with linked sources.
- "Morning, do I need a coat?", "Where are you?" and "What are you wearing?" are
  answered from memory, with no tool call.
- "What time is it in Tokyo?" calls `get_local_time`.
- "I've switched off your lamp" calls `update_space`, and a **new** chat still has
  the lamp off.
- "Remember I take my coffee black" appears under `preferences` in Memories.

### 4. Reach it from your phone (Tailscale)

1. In the Tailscale admin console, under *DNS*, enable **MagicDNS** and **HTTPS
   Certificates**.
2. On the Mac, with the Tailscale app signed in, publish LibreChat to your tailnet
   only. **Never use `tailscale funnel`**, which would make it public. If
   `tailscale` isn't on your PATH, use
   `/Applications/Tailscale.app/Contents/MacOS/Tailscale`.
   ```bash
   tailscale serve --bg 3080
   tailscale serve status          # → https://<mac>.<tailnet>.ts.net
   ```
   The serve setting persists across restarts.
3. Set `DOMAIN_CLIENT` and `DOMAIN_SERVER` in `.env` to that URL, then run
   `docker compose restart api`.
4. On the phone, install the Tailscale app and sign in with the same account.
   Open the URL, sign in (with 2FA), and add it to your home screen: *Share → Add
   to Home Screen* on iOS, or *⋮ → Add to Home screen* on Android.
5. Optional:
   - Disable key expiry for the Mac (admin console → *Machines* → the Mac → *Disable
     key expiry*), or Tailscale asks you to re-authenticate it every few months.
   - If other people share your tailnet, restrict access with
     [`ops/tailscale-acl.hujson`](ops/tailscale-acl.hujson). On a tailnet that's
     just your devices, the default policy already limits access to you.

**Check:** with Wi-Fi off, on mobile data, ALASKA works from the home-screen app.
From a device that's not on your tailnet, the URL doesn't load.

### 5. Keep it reachable and safe

- **Sleep.** While the Mac sleeps, your phone can't reach ALASKA. To keep it
  available while it's plugged in, turn on *System Settings → Battery → Options →
  Prevent automatic sleeping on power adapter when the display is off*, or run
  `caffeinate -s` in a terminal while you want it up. Closing the lid still sleeps
  the Mac unless an external display is attached.
- **Backups.** Turn on **Time Machine** if it isn't already. It covers
  `~/Alaska/Data`, including the daily Mongo dumps in `backups/mongo`, plus the repo
  folder with your `persona.md` and `.env`. Store `RESTIC_PASSWORD` from `.env.backup`
  in your password manager anyway, in case you add off-site backups later.
- Optional off-site backups to S3 (restic): run `scripts/bootstrap.sh` (needs AWS
  admin credentials), push to `main`, fill `.env.backup` from
  `terraform -chdir=terraform output`, then `ops/backup.sh init && ops/backup.sh run`.
  Run `ops/backup.sh run` whenever you like.
- Optional alerts: [`ops/healthchecks.md`](ops/healthchecks.md). On a laptop,
  only the digest check is useful.

**Check:** restart the Mac and log in. After Docker Desktop starts, ALASKA works
from your phone with no commands. If it doesn't come back, run
`docker compose up -d` in the repo folder.

### 6. Later (optional): video

Not built yet. The chat model, `gemini-3.8-flash`, accepts video input on
OpenRouter, so the spike starts with spec 5.6 option 1: check whether LibreChat
v0.8.9 forwards an uploaded video to a custom endpoint as a video content part.
If it doesn't, build option 2, a `media-mcp` that uses ffmpeg to extract one frame
every 1–2 s (capped at 30 frames) and a Whisper transcript. Record the outcome in
`CHANGELOG.md`.

---

## Day-to-day use

- **Start a fresh chat each morning**, or at least once a week. The chat is
  working memory; the notes and memory are the source of truth. Each night (or
  when the Mac next wakes), the digest turns yesterday into notes and refreshes
  `yesterday` / `this_week`, so a new chat already knows what's going on.
- **After a restart:** log in, and Docker Desktop brings everything back. If it
  doesn't, run `docker compose up -d` in the repo folder. Your data is in
  `~/Alaska/Data` and survives restarts, `docker compose down`, and image rebuilds.
  Only deleting that folder, or `docker compose down -v` (which removes Docker
  volumes; ALASKA uses only LibreChat's small `librechat-data` volume), loses
  anything.
- **Fix the memory in the UI.** If ALASKA has something wrong about you, edit or
  delete it in the **Memories** panel. Don't argue it out in chat. Leave
  `yesterday`, `this_week` and `now` alone; scheduled jobs overwrite them.
- **Change ALASKA's space by just saying so.** "Your flat's flooded", "you're on a
  train to Edinburgh now", "there's a cat on your desk". It records the change
  and lives with it from then on, in every chat. Ask "what's changed in your
  flat?" for the history, or "reset your space" to go back to the persona's
  default. Don't edit the `space` entry in the Memories panel; space-mcp
  overwrites it on the next change. To change the *default* home, edit the
  YAML under "# Your space" in `persona/persona.md` (this resets the live space to
  the new default).
- **Editing the persona.** `persona/persona.md` is git-ignored, so `git pull` never
  touches it. After editing it, paste it into the agent again, then run
  `docker compose restart space-mcp`. The scheduler picks up `Home:` on its next
  `now` refresh.
- **Moving or travelling?** Change `Home:` in `persona.md` and re-paste the persona
  into the agent. For a short trip, set `ALASKA_HOME_LOCATION` in
  `.env` instead, and clear it when you're back.
- **Review the inbox now and then.** Ask "anything in the inbox?", then tell
  ALASKA which facts to remember. Delete reviewed lines from
  `~/Alaska/Data/notes/inbox.md` if you like.
- **Use temporary chats** for things you don't want remembered. The digest skips
  them.
- **Don't paste sensitive identifiers** (bank, card, ID numbers). The prompts tell
  every model to redact them, but not sending them is better.

---

## Operations

All commands run in the repo folder.

| Task | Command |
|---|---|
| Start / stop | `docker compose up -d` · `docker compose stop` (data is kept either way) |
| Status | `docker compose ps` |
| Logs | `docker compose logs -f api` · `docker compose logs -f scheduler` |
| Re-run a day's digest | `docker compose run --rm digest daily --date 2026-11-26` |
| Rebuild a weekly note | `docker compose run --rm digest weekly --week 2026-W48` (or `last`) |
| Refresh memory only | `docker compose run --rm digest refresh-memory` |
| Refresh the `now` entry | `docker compose run --rm digest now` |
| Backfill old chats | `docker compose run --rm digest backfill --from D --to D` |
| See or reset the space | `cat ~/Alaska/Data/space/state.json` · `tail ~/Alaska/Data/space/history.jsonl` · delete `state.json` and `docker compose restart space-mcp` to reset |
| Mongo dumps | `ls ~/Alaska/Data/backups/mongo` (daily, newest 14 kept) |
| Off-site backup (optional) | `ops/backup.sh run` · `snapshots` · `check` |
| After editing `.env` / `librechat.yaml` | `docker compose restart api` |

Every digest command is idempotent. A re-run overwrites that day's or week's file.

### Updating

```bash
git pull
docker compose up -d --build
```

`git pull` never touches your `persona.md`. If an update changes
`persona-template.md`, compare it with your copy
(`diff persona/persona-template.md persona/persona.md`) and bring across what you
want by hand.

### Upgrading LibreChat

LibreChat's config schema changes quickly, so upgrades are deliberate:

1. Read the release notes for every version between yours and the target.
2. Replace `docker-compose.yml` with the new release's file, verbatim:
   `curl -fsSL https://raw.githubusercontent.com/LibreChat-AI/LibreChat/<tag>/docker-compose.yml -o docker-compose.yml`.
   Diff it, then update the `api` image tag in `docker-compose.override.yml`.
   Check whether the override still makes sense, for example if services were
   renamed or new ones added that need `profiles: [disabled]`.
3. Re-verify every block of `librechat.yaml` against the docs for the new version,
   and bump `version:` to the matching config version.
4. **Re-check the memory write.** Compare `src/alaska/librechat/db.py`
   (its docstring and `set_memory`) with the new
   `packages/data-schemas/src/schema/{memory,message,convo}.ts`,
   `packages/data-schemas/src/methods/memory.ts` and the `countTokens` encoding in
   `packages/api/src/utils/tokenizer.ts`. Update the code and
   `tests/test_librechat_db.py` together. This is the one place the project
   depends on LibreChat's internals.
5. Take a backup (`docker compose restart mongo-dump` writes a fresh dump), then deploy:
   `docker compose pull && docker compose up -d`. Then run
   `docker compose run --rm digest refresh-memory` and check the Memories panel.

---

## CI/CD

| Workflow | Trigger | Does |
|---|---|---|
| `ci.yml` | Push or PR to `main` | gitleaks secret scan. |
| `deploy-terraform.yml` | Changes under `terraform/` | Secret scan. On a PR, `terraform plan` posted as a comment. On `main`, `terraform apply`. Uses OIDC (`AWS_ROLE_ARN`, `AWS_ACCOUNT_ID` secrets, set by `scripts/bootstrap.sh`). |

Nothing is deployed by CI: ALASKA runs on your Mac, which pulls `main` itself
(see "Updating").

---

## Decisions on the spec's open questions

| # | Question | Decision |
|---|---|---|
| 1 | Name and personality | ALASKA. The first draft is `persona/persona-template.md`. Copy it to your private, git-ignored `persona/persona.md` and make it yours. |
| 2 | Models | See [Models](#models). |
| 3 | Video in v1? | No. Phase 2, plan above. |
| 4 | Memory write API? | LibreChat's REST API needs an interactive JWT session, which doesn't work with 2FA for a headless job. So the job writes `memoryentries` directly, matching the v0.8.9 schema exactly, in one isolated function (`librechat/db.py:set_memory`, now also used for `now` and `space`) with a Mongo role limited to that collection. |
| 5 | Summarisation settings? | Supported in v0.8.9 via the top-level `summarization` block (`trigger`, `retainRecent`, custom prompts). The old per-endpoint `summarize` key has been removed. No fallback needed. |
| 6 | Backup tool | Time Machine over `~/Alaska/Data` plus daily Mongo dumps; restic to S3 (pinned Docker image) as the optional off-site layer. |

See [`CHANGELOG.md`](CHANGELOG.md) for every deviation from the spec.
