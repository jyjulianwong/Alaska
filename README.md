# ALASKA

**A**wkward, **L**azy, **A**ntisocial, **S**uspicious, **K**inda-meh **A**ssistant.

A personal assistant that feels like texting one consistent character: a fixed
persona, long-term memory you can edit, recall of yesterday and last week,
sensible handling of very long chats, web search, image understanding, awareness
of its local time and weather, and a home of its own: a space it lives in, which
you can change as you chat. It runs in Docker on your MacBook and is reachable from
your phone only over your Tailscale tailnet, and only while the Mac is awake.
Nothing is exposed to the public internet.

One deployment can serve several people: closed registration means you create
each account, and from there everyone gets their own persona, home location,
notes, space and memory — never visible to anyone else. See
[Adding another user](#adding-another-user).

It's mostly configuration. [LibreChat](https://www.librechat.ai) does the chat,
agents, memory and summarisation; [OpenRouter](https://openrouter.ai) supplies the
models. The custom code is limited to: three small MCP servers (diary notes; local
time and weather; the assistant's space), a nightly digest job, and the backup
scripts.

> Originally built from the spec in [`docs/SPEC-V1.md`](docs/SPEC-V1.md), kept only as
> a historical record and no longer authoritative. Every deviation from it, and why,
> is in [`CHANGELOG.md`](CHANGELOG.md). Code-level detail is in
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
            CTX["geolocation-mcp<br/>custom · time + weather"]
            SPACE["space-mcp<br/>custom · its surroundings"]
            MONGO[("mongodb 8.0<br/>auth on")]
            SCHED["scheduler<br/>now every 10 min<br/>nightly digest + catch-up"]
            DUMP["mongo-dump<br/>daily, keeps 14"]
        end

        DATA[("~/Alaska/Data<br/>mongo · notes · space<br/>librechat · backups/mongo")]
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
 │   ├─ geolocation-mcp custom  — local time + weather, internal + egress, no data
 │   ├─ space-mcp    custom     — the assistant's surroundings, internal only
 │   ├─ scheduler    custom     — `now` every 10 min; nightly digest, catches up after sleep
 │   └─ mongo-dump   mongo      — daily dump into the data folder, keeps 14
 ├─ ~/Alaska/Data/{mongo,notes,space,librechat,backups/mongo}   data, outside git and iCloud
 ├─ backups: daily Mongo dumps on the Mac (off-site backup is on you — not supported out of the box)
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
them (no auto-writing durable facts in v1). Ask ALASKA "anything in the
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
        D->>OR: weekly_digest prompt + that ISO week's dailies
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
├── persona/
│   ├── persona-template.md       # committed, public-safe template of the agent's instructions
│   └── <email>.md                # one per registered user, git-ignored, private, read by the services
├── src/alaska/
│   ├── common/                   # settings, JSON logging, date/week/path rules, healthchecks
│   ├── notes_mcp/                # notes MCP server (notes.py logic, server.py wiring)
│   ├── context/                  # library: geocoding, clock, weather, home, the `now` entry
│   ├── geolocation_mcp/          # time + weather MCP server
│   ├── space/                    # library: the space tree, persona default, persistent store
│   ├── space_mcp/                # space MCP server (get/update/reset/history)
│   ├── librechat/                # db.py: ALL LibreChat schema knowledge + memory writes
│   └── digest/                   # digest + scheduler: pipeline.py, scheduler.py, openrouter.py,
│       └── prompts/              #   CLI (__main__.py); daily_digest, weekly_digest, memory_refresh
├── docker/                       # one Dockerfile per image: notes-mcp, geolocation-mcp,
│                                 #   space-mcp, digest (also runs the scheduler)
├── mongo/init/                   # first-start Mongo users (least privilege per client)
├── ops/                          # healthchecks.md, tailscale-acl.hujson (optional),
│                                 #   librechat-overrides/
│                                 #   (temporary iOS layout patch; TODO: LibreChat#4891)
├── scripts/                      # setup.sh (one-time local setup), generate_secrets.sh
├── tests/                        # pytest, with fixture notes
└── .github/workflows/            # ci.yml (secret scan)
```

---

## Models

Every role uses one model, `x-ai/grok-4.20`. Prices are from OpenRouter's live
model list on 2026-11-28. Change them in `librechat.yaml` (chat, titles, memory,
summary) and `ALASKA_DIGEST_MODEL` (digest).

| Role | Model | $/M tokens in · out | Why |
|---|---|---|---|
| **CHAT_MODEL** | `x-ai/grok-4.20` | 1.25 · 2.50 | Multimodal (text, image and file input), tool calling, optional reasoning, 2M context. Cached input is billed at 0.20/M, which suits the stable persona-plus-memory prefix sent with every message. No video input: see [6. Later (optional): video](#6-later-optional-video). |
| **MEMORY_MODEL** | `x-ai/grok-4.20` | 1.25 · 2.50 | Reliable at tool calls, which is all the memory agent does (`set_memory` / `delete_memory`). Also writes chat titles and summaries. |
| **DIGEST_MODEL** | `x-ai/grok-4.20` | 1.25 · 2.50 | The 2M context fits a full week of transcripts in one call, and it's good at "summarise only what's there". |

One model for every role keeps your private transcripts with a single provider
(xAI, via OpenRouter). The trade-off is cost: the memory, title, summary and digest
work used to run on models about ten times cheaper. To cut cost, move those roles
back to a cheaper model; the chat model is the one that matters for quality.

**Rough cost:** the digest is about $1/month or less. Chat depends on usage: on the
order of $10–25/month for daily phone use, since the memory agent also runs on
most messages and summarisation keeps contexts small. **Set a monthly limit on both OpenRouter keys.** The digest logs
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
- Optional: a Healthchecks.io account.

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

ALASKA_GEOLOCATION_MCP_HOST=127.0.0.1 uv run alaska-geolocation-mcp
# → MCP at http://127.0.0.1:8001/mcp (calls Open-Meteo live)

ALASKA_SPACE_MCP_HOST=127.0.0.1 ALASKA_SPACE_DIR=/tmp/alaska-space uv run alaska-space-mcp
# → MCP at http://127.0.0.1:8002/mcp (no memory sync without ALASKA_MONGO_URI)
# All three servers are multi-user: calls need an X-Alaska-User-Email: <email> header
# (what LibreChat forwards), or they fail closed with "no 'X-Alaska-User-Email' header".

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
   It creates `.env` and `.env.backup` with every secret generated, fills `UID`,
   `GID` and `ALASKA_DATA_ROOT_DIR=~/Alaska/Data`, and creates the data folders.
   The data lives **outside** the repo and out of Desktop/Documents, because
   iCloud Drive may sync those, and syncing a live database corrupts it. Your
   private persona file needs `ALASKA_AGENT_OWNER_EMAIL` set first (next step), so
   if it isn't yet, re-run `scripts/setup.sh` after step 4.
3. Edit `persona/<your-email>.md`: the voice, `Home: **City, Country**` under
   "Where you are", and the default space under "# Your space". Then run
   `uv run pytest -q` to check your Home line and space YAML parse.
4. In `.env`, set `OPENROUTER_KEY` (chat key), `ALASKA_OPENROUTER_API_KEY` (digest
   key) and `ALASKA_AGENT_OWNER_EMAIL` (the email you'll register with — not a
   privileged account, just the default identity for manual commands; every
   registered user gets their own full ALASKA automatically).

### 2. Start it and create your account

1. Start the stack:
   ```bash
   docker compose up -d --build
   docker compose ps          # all healthy after a minute or two
   docker compose logs api | grep -iE "error|invalid|unrecognized"   # expect nothing
   ```
   `space-mcp` starts fine even before anyone's persona file exists — it only
   needs one, per user, lazily, on that user's first space-related tool call.
2. Open <http://localhost:3080> and **register**, using the email from `.env` and a
   strong, unique password.
3. Close registration: set `ALLOW_REGISTRATION=false` in `.env`, then run
   `docker compose restart api space-mcp`. Check the sign-up link has gone.
   LibreChat reads `.env` only at startup; restarting space-mcp makes it write the
   `space` memory entry now that your account exists.

### 3. Create the ALASKA agent

1. Open the Agent Builder in the side panel and create:
   - **Name:** `ALASKA`
   - **Model:** provider `OpenRouter`, model `x-ai/grok-4.20`
   - **Instructions:** everything in your `persona/<your-email>.md` (not the
     template) below the `---` line. You'll repeat this paste whenever you edit
     the persona: see [Updating your agent's persona](#updating-your-agents-persona)
   - **Model parameters:** *Max context tokens* = `75000`. This drives the
     summarisation trigger.
   - **Capabilities:** *Web Search* on, file upload on.
   - **MCP tools:** **ALASKA Notes** (5), **ALASKA Geolocation** (2) and **ALASKA
     Space** (4), all of their tools.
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

### Adding another user

Registration stays closed (step 2), so this is the only way anyone gets access —
fully under your control. Each person gets their own persona, home location,
notes, space and memory; nobody can see anyone else's. There's no extra container
or port to add: every MCP server already serves every user, keyed by whichever
account LibreChat forwards on each call.

1. In LibreChat, create their account yourself (**Admin panel → Users → Create
   user**, or temporarily set `ALLOW_REGISTRATION=true`, let them register once,
   then set it back to `false` and restart `api`).
2. `cp persona/persona-template.md persona/<their-email>.md`, then have them (or
   you, with them) edit it: voice, `Home:`, default space.
3. In the LibreChat UI, create **their own** Agent (Agent Builder), with that
   file's contents as its Instructions, and the same **ALASKA Notes**, **ALASKA
   Geolocation** and **ALASKA Space** MCP tools as yours — these are shared tool
   *registrations*, not shared data; each call is scoped to whoever's logged in.
   Set it as their default agent (their own Settings, not yours).
4. That's it — no restart, no edit to `librechat.yaml` or compose. Their `now`
   appears within 10 minutes of their first message or digest run.

**Check:** ask ALASKA, from their account, something that would only be true for
you (your home city, something in your notes). It should have no idea — and vice
versa.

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
   Open the URL, sign in, and add it to your home screen: *Share → Add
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
- **Backups.** The `mongo-dump` service keeps daily database dumps in
  `~/Alaska/Data/backups/mongo`, but only on the Mac: they don't survive losing it.
  Off-site backup isn't supported out of the box — if you want a copy off the
  Mac, set it up yourself (e.g. restic to a cloud bucket of your choice).
- Optional alerts: [`ops/healthchecks.md`](ops/healthchecks.md). On a laptop,
  only the digest check is useful.

**Check:** restart the Mac and log in. ALASKA should work from your phone with no
commands. Also tick *Launch Tailscale at login* in Tailscale's settings. If it
doesn't come back, see
[Restarting after the Mac shuts down](#restarting-after-the-mac-shuts-down).

### 6. Later (optional): video

Not built yet. The chat model, `x-ai/grok-4.20`, has no video input on
OpenRouter, so sending the video straight to the chat model needs a
video-capable chat model first, such as a Gemini model. Otherwise, go straight to
a `media-mcp` that uses ffmpeg to extract one frame
every 1–2 s (capped at 30 frames) and a Whisper transcript. Record the outcome in
`CHANGELOG.md`.

---

## Day-to-day use

- **Start a fresh chat each morning**, or at least once a week. The chat is
  working memory; the notes and memory are the source of truth. Each night (or
  when the Mac next wakes), the digest turns yesterday into notes and refreshes
  `yesterday` / `this_week`, so a new chat already knows what's going on.
- **After a restart:** log in, and Tailscale and Docker Desktop bring everything
  back (details and fixes:
  [Restarting after the Mac shuts down](#restarting-after-the-mac-shuts-down)).
  Your data is in
  `~/Alaska/Data` and survives restarts, `docker compose down`, and image rebuilds.
  Only deleting that folder, or `docker compose down -v` (which removes Docker
  volumes; ALASKA uses only LibreChat's small `librechat-data` volume), loses
  anything.
- **Fix the memory directly.** If ALASKA has something wrong about you, edit or
  delete it in the **Memories** panel, or correct the daily note it came from.
  Don't argue it out in chat. See
  [Editing your agent's memory](#editing-your-agents-memory).
- **Change ALASKA's space by just saying so.** "Your flat's flooded", "You're on a
  train to Edinburgh now", "There's a cat on your desk". It records the change
  and lives with it from then on, in every chat. Ask "What's changed in your
  flat?" for the history, or "Reset your space" to go back to the persona's
  default. Don't edit the `space` entry in the Memories panel; space-mcp
  overwrites it on the next change. To change the *default* home, edit the
  YAML under "# Your space" in `persona/<your-email>.md` (this resets the live
  space to the new default; see [Updating your agent's persona](#updating-your-agents-persona)).
- **Editing the persona:** see [Updating your agent's persona](#updating-your-agents-persona).
  The short version: edit the file, then paste it into the agent again.
- **Moving or travelling?** Change `Home:` in `persona/<your-email>.md` and
  re-paste the persona into the agent ([how](#updating-your-agents-persona)). For
  a short trip, set `ALASKA_HOME_LOCATION` in `.env` instead (this overrides home
  for **every** user at once — the whole household travelling, not just you), and
  clear it when you're back.
- **Review the inbox now and then.** Ask "anything in the inbox?", then tell
  ALASKA which facts to remember. Delete reviewed lines from
  `~/Alaska/Data/notes/<your-email>/inbox.md` if you like.
- **Use temporary chats** for things you don't want remembered. The digest skips
  them.
- **Don't paste sensitive identifiers** (bank, card, ID numbers). The prompts tell
  every model to redact them, but not sending them is better.

## Updating your agent's persona

Your persona exists in **two copies**, and they do different jobs (each user has
their own pair):

| Copy | Read by | Edit it? |
|---|---|---|
| `persona/<your-email>.md` (git-ignored, yours) | **You**, as the master copy. The services also read it: the `Home:` line (time, weather, the `now` entry) and the YAML under `# Your space` (the default space) | **Yes, always here** |
| Your ALASKA agent's **Instructions** in LibreChat | The chat model, on every message | **No.** Replace it from the file, as below |

LibreChat keeps the agent's instructions in its own database, so editing the file
doesn't change what the model reads until you paste it in again. The two copies
drift apart silently, so treat step 3 as part of every edit.

### Every time you change the persona

1. **Edit `persona/<your-email>.md`**, never the template and never the Instructions box.
2. **Check it still parses** (the `Home:` line and the space YAML):
   ```bash
   uv run pytest -q tests/test_now.py tests/test_space.py
   ```
3. **Update your agent.** In the Agent Builder, select your ALASKA. Select
   everything in **Instructions** and replace it with everything **below the
   `---` line** in `<your-email>.md` (not the `<!-- … -->` header above it). Save.
4. **If you changed the YAML under `# Your space`:** nothing more to do — the next
   `get_space`/`update_space` call (yours or the model's) notices the default
   changed and **resets the live space** to it automatically: changes made in
   chat (lamp off, the cat) are dropped, though `space_history` keeps a record.
   No restart needed. For a one-off change instead, tell ALASKA in chat rather
   than editing the default.
5. **Start a new chat.** Open chats also use the new instructions from their next
   message, but earlier replies stay in the old voice.

### What each part of the file affects

| You changed… | Takes effect | Steps needed |
|---|---|---|
| Voice, rules, anything else | After you paste it into the agent | 1, 2, 3, 5 |
| `Home: **City, Country**` | Tools: their next call. `now`: within 10 min (`docker compose run --rm digest now` to force) | 1, 2, 3 (so the model's copy agrees) |
| The YAML under `# Your space` | On the next space tool call (no restart) | 1, 2, 3 |

### Rules that keep it working

- **Keep the structure the code reads:** the `Home: **City, Country**` line, the
  `# Your space` heading, and a fenced ```` ```yaml ```` block under it. Everything
  else (wording, sections, length) is up to you.
- **Never put the date or time in the persona**, nor LibreChat's
  `{{current_date}}`-style variables. They would move the whole persona out of the
  prompt cache, making every message cost more. ALASKA gets the time from `now`.
- **Renaming the assistant** goes beyond the persona. "ALASKA" also appears in the
  agent's name, the `modelSpecs` label in `librechat.yaml`, and the digest prompts
  (`src/alaska/digest/prompts/`).
- **Some behaviour isn't in the persona at all.** What the memory agent saves is
  `memory.agent.instructions` in `librechat.yaml`, as is how long chats are
  summarised (`summarization`). Restart `api` after editing those.
- **`git pull` never touches `persona/<email>.md`.** If an update improves
  `persona-template.md`, compare (`diff persona/persona-template.md
  persona/<your-email>.md`) and copy across what you want, then follow the steps
  above. Do this once per user.
- **Recreating the agent** gives it a new id. Put the new id in `modelSpecs` in
  `librechat.yaml` and restart `api`, or every new chat fails to load.

## Editing your agent's memory

ALASKA's memory lives in several places (see [Where memory lives](#where-memory-lives)).
They're all yours to inspect, correct and delete, but each works differently. Paths
below use the default data folder, `~/Alaska/Data` (`ALASKA_DATA_ROOT_DIR`), under
your own email's subdirectory — everyone's notes and space live side by side there,
one subdirectory per registered user, never shared.

| What | Where | Inspect | Update | Delete |
|---|---|---|---|---|
| **Daily notes** | `~/Alaska/Data/notes/<your-email>/daily/YYYY-MM-DD.md` | Open the file, or ask ALASKA | Edit the file | Delete the file |
| **Weekly notes** | `~/Alaska/Data/notes/<your-email>/weekly/YYYY-Www.md` | Open the file, or ask ALASKA | Edit the file | Delete the file |
| **Inbox** (unconfirmed facts) | `~/Alaska/Data/notes/<your-email>/inbox.md` | Open it, or "anything in the inbox?" | Edit the file | Delete lines |
| **Facts about you**: `profile`, `preferences`, `people`, `projects`, `routines` | LibreChat → **Memories** panel | Memories panel | Edit there, or tell ALASKA | Delete there, or "forget …" |
| **`yesterday`, `this_week`** | Memories panel (rebuilt from the daily notes) | Memories panel | Edit the daily notes, then refresh (below) | Rebuilt nightly |
| **`now`** (time + weather), **`space`** | Memories panel (written by the jobs) | Memories panel | Don't. Overwritten within 10 min / on the next space change | Don't |

### Daily and weekly notes

These are plain Markdown files, one per day and one per ISO week (Monday to Sunday;
`2026-W48` is 23–29 Nov 2026). ALASKA reads them through its notes tools each time
it answers a question about the past.

**Inspect**
```bash
ls ~/Alaska/Data/notes/<your-email>/daily ~/Alaska/Data/notes/<your-email>/weekly
open ~/Alaska/Data/notes/<your-email>/daily/2026-11-26.md   # or cat, or any editor
grep -ril "pottery" ~/Alaska/Data/notes/<your-email>           # find a topic
```
Or ask ALASKA: "what's in your notes for 26 November?", "list your recent notes",
"search your notes for pottery". These are the same tools it uses itself
(`get_day`, `list_recent`, `search_notes`).

**Update**: edit the file in any editor. The change is live immediately; nothing
needs restarting.
- Keep the front matter (the `---` block at the top) and the `## Summary`,
  `## Decisions`, etc. headings. The first line under `## Summary` is what
  `list_recent` shows, and `## New facts about the owner` is what feeds the inbox.
- **Your edits are safe from the nightly job.** The scheduler only digests days it
  hasn't done before, so it never revisits an edited day.
- **Your edits are not safe from a manual re-run.** `digest daily --date …` and
  `digest backfill` overwrite that day's file. So does the Sunday rollup for its
  weekly note.
- **Weekly notes are built from the dailies** when a week's Sunday is digested. Fix
  a daily before then and the fix flows into the weekly; after that, edit the
  weekly as well.
- **`yesterday` and `this_week` don't update by themselves** when you edit a note.
  Rebuild them from the edited files:
  ```bash
  docker compose run --rm digest refresh-memory                    # yesterday + this week
  docker compose run --rm digest refresh-memory --date 2026-11-26  # as of a given day
  ```

**Regenerate from the original chats**, discarding any edits to that day or week:
```bash
docker compose run --rm digest daily --date 2026-11-26
docker compose run --rm digest weekly --week 2026-W48     # or: --week last
docker compose run --rm digest refresh-memory
```
A day with no messages left in LibreChat is skipped, and its existing note is kept.

**Delete**
```bash
rm ~/Alaska/Data/notes/<your-email>/daily/2026-11-26.md
rm ~/Alaska/Data/notes/<your-email>/weekly/2026-W48.md  # falls back to that week's dailies
docker compose run --rm digest refresh-memory  # if it was yesterday or this week
```
Then remove that day's `## 2026-11-26` block from `inbox.md` if it has one.

**To make ALASKA truly forget a day**, deleting the note isn't enough: the
conversations are still in LibreChat, and a later `daily` or `backfill` would
rebuild the note from them.
1. Delete the day's conversations in LibreChat (each chat's menu → *Delete*).
2. Delete the daily note, edit or delete that week's weekly note, and remove the
   day's block from `inbox.md`.
3. Run `docker compose run --rm digest refresh-memory`.
4. Remember the backups. The daily Mongo dumps in `~/Alaska/Data/backups/mongo`
   (14 kept, so gone after two weeks) and any off-site backups you've set up
   yourself still hold the old copies until they age out.

### The inbox

`~/Alaska/Data/notes/<your-email>/inbox.md` collects "new facts about the owner"
that the digest spotted but **did not** save to memory. Nothing in it is used
until you confirm it.
- **Review:** ask "anything in the inbox?". To keep a fact, tell ALASKA "remember
  that …", or add it in the Memories panel.
- **Edit or delete** lines freely in any editor. Reviewed lines can simply go.
- Re-running a day's digest replaces that day's `## YYYY-MM-DD` block. Other days
  are untouched.

### Facts about you (the Memories panel)

`profile`, `preferences`, `people`, `projects` and `routines` are saved by LibreChat's
memory agent while you chat. They're injected into every message, so wrong ones
matter.
- **Inspect / edit / delete:** open the **Memories** panel in LibreChat's side
  panel. Edits take effect from the next message.
- **In chat:** "remember that I…", "forget that I…", "that's wrong, actually…".
- **Per chat:** switch memory off for one conversation with the toggle (Settings →
  Personalization), or use a **temporary chat**, which the digest also skips.
- **Size limit:** all entries together are capped at 2,500 tokens. Once full, new
  memories are refused, so prune old or vague entries now and then.

### The job-owned entries: `yesterday`, `this_week`, `now`, `space`

These also show in the Memories panel, but programs write them. Edits made there
don't last:
- **`yesterday` / `this_week`:** rebuilt from the daily notes every night (or when
  the Mac wakes). To change them, edit the notes and run `refresh-memory`, as
  above.
- **`now`:** rewritten every 10 minutes from the clock and the weather.
- **`space`:** rewritten whenever the space changes. Change it by telling ALASKA
  ("I've switched off your lamp"), or "reset your space" for the persona's
  default. Inspect the full state and its history with
  `cat ~/Alaska/Data/space/<your-email>/state.json` and
  `tail ~/Alaska/Data/space/<your-email>/history.jsonl`, or ask "what's changed
  in your flat?".

Deleting any of the four in the panel is harmless: each comes back on its next
refresh.

### Long chats

When a chat gets long, LibreChat replaces its older turns with a summary
checkpoint. That summary belongs to the conversation and isn't editable. To
correct something in it, say so in the chat, or start a new chat. The nightly
notes are built from the original messages, not from the summary.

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
| Date chat titles now | `docker compose run --rm digest date-titles` (the scheduler does it every minute) |
| Backfill old chats | `docker compose run --rm digest backfill --from D --to D` |
| See or reset the space | `cat ~/Alaska/Data/space/<email>/state.json` · `tail ~/Alaska/Data/space/<email>/history.jsonl` · delete `state.json` to reset (no restart needed; it's picked up lazily) |
| Mongo dumps | `ls ~/Alaska/Data/backups/mongo` (daily, newest 14 kept) |
| After editing `.env` / `librechat.yaml` | `docker compose restart api` |

Every digest command is idempotent. A re-run overwrites that day's or week's file.
Every manual command above defaults to `ALASKA_AGENT_OWNER_EMAIL`; add `--user
<email>` to act on another registered user instead, e.g.
`docker compose run --rm digest daily --user partner@example.com --date 2026-11-26`.

### Chat titles start with the date

LibreChat names each chat with a short generated title. Every minute, the
`scheduler` prefixes it with the day the chat started, in your time zone:
"2026-11-27: Trains to Edale". So after a chat is named, its date appears within
about a minute (refresh the sidebar if it doesn't).

- Chats still called "New Chat" wait until the title model names them.
  Temporary chats are skipped.
- A title that already starts with a date is left alone. To keep a different
  name, rename the chat to start with a date (`2026-12-25 Christmas`); otherwise
  your new name gets a prefix too.
- Existing chats are prefixed as well, the first time it runs.
- The chat's position in the sidebar doesn't change.
- **Databases created before 2026-11-28** need a one-off permission grant. Without
  it, `docker compose logs scheduler` warns "can't update chat titles":
  ```bash
  docker compose exec -T mongodb sh -c 'mongosh --quiet -u root \
    -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin LibreChat' \
    < mongo/migrations/2026-11-28-chat-title-dates.js
  ```
- To turn it off, remove `date_titles=date_titles_job` from
  `src/alaska/digest/__main__.py` and run `docker compose up -d --build scheduler`.

### Restarting after the Mac shuts down

After a restart, a shutdown, or a flat battery, **logging in is normally all it
takes**. Nothing needs re-running.

**What comes back by itself, in order:**
1. **Tailscale** starts at login and reconnects. Its `tailscale serve` setting is
   saved, so `https://<mac>.<tailnet>.ts.net` is published again.
2. **Docker Desktop** starts at login and restarts every ALASKA container
   (`restart: unless-stopped`): LibreChat, Mongo, the three MCP servers, the
   scheduler and mongo-dump.
3. **LibreChat** is usable a minute or two later, on the Mac and the phone.
4. **The scheduler catches up within a minute:** a fresh `now` (date, time,
   weather), then the nightly digest for any days missed while the Mac was off,
   up to 7 back.

**Settings this depends on** (set once, during setup):

| Setting | Where |
|---|---|
| Start Docker Desktop when you sign in | Docker Desktop → *Settings → General* |
| Launch Tailscale at login | Tailscale menu → *Settings* |
| Tailscale serve, published with `--bg` | `tailscale serve --bg 3080` (once) |

**Never needed after a restart:** `tailscale serve`, `scripts/setup.sh`,
`docker compose build`, re-pasting the persona, or recreating the agent. Your data
in `~/Alaska/Data` survives restarts, `docker compose down` and rebuilds.

**Check it's back** (in the repo folder):
```bash
docker compose ps            # 7 services Up; api, mongodb and the *-mcp show (healthy)
tailscale serve status       # https://<mac>.<tailnet>.ts.net (tailnet only) → 127.0.0.1:3080
```
Then open ALASKA on your phone. The Memories panel's `now` entry should show the
current time within about ten minutes.

**If something didn't come back:**

| Symptom | Fix |
|---|---|
| `docker compose ps` shows nothing, or "Cannot connect to the Docker daemon" | Open Docker Desktop, wait for it to say *running*, then `docker compose up -d` |
| Some containers are missing or `Exited` | `docker compose up -d` (safe to run any time; it only starts what's down) |
| ALASKA says it can't load your space, or your `Home:` line isn't found | A bad or missing `persona/<your-email>.md` — check its space YAML and `Home:` line, see [Updating your agent's persona](#updating-your-agents-persona) |
| Works on the Mac, not the phone | Is Tailscale on and connected on **both**? `tailscale serve status` empty? Run `tailscale serve --bg 3080` |
| Tailscale asks you to log in again | The Mac's device key expired. Log in, and consider disabling key expiry for it in the admin console |
| Phone says the page can't be reached, but nothing else is wrong | The Mac is asleep. Wake it, and see *Sleep* under [Keep it reachable and safe](#5-keep-it-reachable-and-safe) |

**Shut down cleanly when you can.** Quitting Docker Desktop (or running
`docker compose stop`) before a planned shutdown lets Mongo close its files
neatly. An unexpected power cut is usually fine too, since Mongo recovers on the
next start. If it ever doesn't, restore the latest daily dump
([`ops/restore.md`](ops/restore.md), case A).

**Sleep isn't a restart.** When the Mac sleeps, everything pauses and resumes on
wake with nothing to do. The scheduler refreshes `now` within a minute and catches
up any missed digests.

### Updating

```bash
git pull
docker compose up -d --build
```

`git pull` never touches anyone's `persona/<email>.md`. If an update changes
`persona-template.md`, see
[Updating your agent's persona](#updating-your-agents-persona).

### iOS home-screen layout patch (temporary)

<!-- TODO: LibreChat#4891 workaround. Delete this section once fixed upstream. -->

In the iOS home-screen app, LibreChat v0.8.9's message box ignores the iPhone's
bottom safe area: its square bottom corners are clipped by the rounded display and
its controls sit in the home-indicator zone. That's an upstream bug (reported; the
earlier report #4891 was locked unfixed). Until it's fixed, ALASKA adds a small
script to LibreChat's page that pads the message box above the home indicator.
Normal browser tabs and desktop are untouched.

| Piece | Role |
|---|---|
| `ops/librechat-overrides/alaska-mobile.js` | The fix. Finds the message box by its shape (rounded top, square bottom), not by LibreChat's generated class names, and adds `env(safe-area-inset-bottom)` padding. Only runs in standalone (home-screen) mode |
| `scripts/patch_librechat_index.sh` | Copies `index.html` out of the pinned LibreChat image, adds one `<script>` tag, and adds `viewport-fit=cover` to the viewport tag (without it iOS reports the safe area as 0). Its output, `ops/librechat-overrides/index.html`, is git-ignored and version-specific |
| `docker-compose.override.yml` | Mounts both into the `api` container |
| `scripts/setup.sh` | Runs the patch script on a fresh setup |

- **After every LibreChat upgrade**, re-run `scripts/patch_librechat_index.sh`, then
  `docker compose up -d --force-recreate api` (step 5 of [Upgrading LibreChat](#upgrading-librechat)).
- **After editing `alaska-mobile.js`**, run `docker compose up -d --force-recreate api`:
  a plain restart can keep serving the old copy, because the container's file
  mount still points at the replaced file.
- **Check it's being served:**
  `curl -s --compressed http://127.0.0.1:3080/ | grep -c alaska-mobile` should print
  `1`.
- **To remove it** once upstream fixes the bug: delete everything tagged
  `TODO: LibreChat#4891` (`grep -rn "TODO: LibreChat#4891" .`), then
  `docker compose up -d api`.
- **If a LibreChat redesign changes the message box's shape**, the script matches
  nothing and does nothing: harmless, but the gap returns.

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
5. <!-- TODO: LibreChat#4891 workaround. Drop this step once fixed upstream. -->
   **Regenerate the iOS page patch** for the new image:
   `scripts/patch_librechat_index.sh` (see
   [iOS home-screen layout patch](#ios-home-screen-layout-patch-temporary)). First
   check whether the new release fixes the composer's bottom safe area; if it does,
   remove the patch instead.
6. Take a backup (`docker compose restart mongo-dump` writes a fresh dump), then deploy:
   `docker compose pull && docker compose up -d`. Then run
   `docker compose run --rm digest refresh-memory` and check the Memories panel.

---

## CI/CD

| Workflow | Trigger | Does |
|---|---|---|
| `ci.yml` | Push or PR to `main` | gitleaks secret scan. |

Nothing is deployed by CI: ALASKA runs on your Mac, which pulls `main` itself
(see "Updating").

---

## Decisions on the spec's open questions

| # | Question | Decision |
|---|---|---|
| 1 | Name and personality | ALASKA. The first draft is `persona/persona-template.md`. Copy it to your private, git-ignored `persona/<your-email>.md` and make it yours — each registered user does the same for their own. |
| 2 | Models | See [Models](#models). |
| 3 | Video in v1? | No. Planned for later; see [6. Later (optional): video](#6-later-optional-video). |
| 4 | Memory write API? | LibreChat's REST API needs a logged-in JWT session, so a headless job would have to store your password and replay the login. So the job writes `memoryentries` directly, matching the v0.8.9 schema exactly, in one isolated function (`librechat/db.py:set_memory`, now also used for `now` and `space`) with a Mongo role limited to that collection. |
| 5 | Summarisation settings? | Supported in v0.8.9 via the top-level `summarization` block (`trigger`, `retainRecent`, custom prompts). The old per-endpoint `summarize` key has been removed. No fallback needed. |
| 6 | Backup tool | Daily Mongo dumps on the Mac (the `mongo-dump` service). No off-site backup out of the box — that's on each developer to set up themselves. |

See [`CHANGELOG.md`](CHANGELOG.md) for every deviation from the spec.
