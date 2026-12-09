# Architecture

A map of how ALASKA is put together, where the code lives, and how data moves. All
diagrams are [Mermaid](https://mermaid.js.org/): GitHub renders them inline, and
they're plain text you can edit, or paste into <https://mermaid.live>.

- [1. Network and exposure](#1-network-and-exposure)
- [2. A chat turn](#2-a-chat-turn)
- [3. Deployables and import rules](#3-deployables-and-import-rules)
- [4. The digest pipeline](#4-the-digest-pipeline)
- [5. Data formats](#5-data-formats)
- [6. Time rules](#6-time-rules)
- [7. Security model](#7-security-model)
- [8. Where to find things](#8-where-to-find-things)

---

## 1. Network and exposure

There's exactly one way in: Tailscale Serve, to a port bound on loopback. Mongo and
the notes server sit on a Docker network marked `internal: true`, so they have no
route to the internet or the LAN.

```mermaid
flowchart TB
    subgraph tailnet["Tailnet (WireGuard): only your own devices"]
        DEV["Phone / laptop"]
    end

    subgraph host["Your MacBook (Docker Desktop; nothing published except loopback)"]
        SERVE["tailscale serve :443<br/>(TLS via MagicDNS cert)"]
        LO["127.0.0.1:3080<br/>(the only published port)"]

        subgraph egress["Docker network: egress"]
            API["api (LibreChat)"]
            DIGEST["digest (one-shot)"]
        end
        subgraph internal["Docker network: internal (internal: true)"]
            MONGO[("mongodb")]
            MCP["notes-mcp :8000"]
            SPC["space-mcp :8002"]
        end
        subgraph both["internal + egress"]
            CTX["geolocation-mcp :8001"]
        end
    end

    INTERNET(["OpenRouter · Keenable · Open-Meteo · Healthchecks.io"])

    DEV --> SERVE --> LO --> API
    API --> MONGO
    API --> MCP
    API --> CTX
    API --> SPC
    SPC --> MONGO
    CTX -- outbound --> INTERNET
    DIGEST --> MONGO
    API -- outbound --> INTERNET
    DIGEST -- outbound --> INTERNET
```

`api`, `digest` and `geolocation-mcp` are attached to both networks
(geolocation-mcp only needs egress, to fetch weather; it holds no data).
`mongodb`, `notes-mcp` and `space-mcp` are on `internal` only. LibreChat's SSRF
guard blocks private addresses by default, so `librechat.yaml` exempts exactly
`notes-mcp:8000`, `geolocation-mcp:8001` and `space-mcp:8002`
(`mcpSettings.allowedAddresses`).

**Multi-user, one shared set of containers.** There is no per-user container or
port: every MCP server serves every registered user, scoped on each call by the
`X-Alaska-User-Email` header LibreChat forwards (`{{LIBRECHAT_USER_EMAIL}}`, refreshed
before every call) — see §7.

---

## 2. A chat turn

```mermaid
sequenceDiagram
    autonumber
    participant U as Owner (phone)
    participant LC as LibreChat (ALASKA agent)
    participant M as MongoDB
    participant MA as Memory agent<br/>(grok-4.20)
    participant OR as OpenRouter<br/>(grok-4.20)
    participant N as notes-mcp
    participant C as geolocation-mcp
    participant S as space-mcp
    participant W as Web search

    U->>LC: message (+ image)
    LC->>M: load memory entries (≤ 2,000 tokens)
    Note over LC: System prompt = persona (stable, cache-marked)<br/>+ dynamic tail: memory, incl. `now` (date, time,<br/>weather at home), `space` (its surroundings)<br/>and dated yesterday/this_week<br/>+ summary checkpoint (if any)<br/>+ last ≤ 20 turns verbatim.
    LC->>OR: completion (tools: notes ×5, time + weather, web_search)
    opt exact minute, another place, or a fuller forecast
        OR-->>LC: tool call get_local_time / get_weather (no location = home)
        LC->>C: MCP call
        C-->>LC: local time from zoneinfo · Open-Meteo forecast (cached 10 min)
        LC->>OR: tool result
    end
    opt the owner changes the space (or ALASKA acts in it)
        OR-->>LC: tool call update_space(set ["lighting = off"], by "owner")
        LC->>S: MCP call
        S->>S: apply · size check · state.json + history.jsonl
        S->>M: upsert memory `space` (next message and new chats see it)
        S-->>LC: the updated space
        LC->>OR: tool result → reply in character
    end
    opt question about the past
        OR-->>LC: tool call get_day / get_week / search_notes
        LC->>N: MCP call (streamable HTTP)
        N-->>LC: ≤ 8,000 chars of markdown
        LC->>OR: tool result
    end
    opt time-sensitive question
        OR-->>LC: tool call web_search
        LC->>W: search + scrape
        LC->>OR: results with sources
    end
    OR-->>LC: answer
    LC-->>U: answer (with citations)
    par after the turn
        LC->>MA: last 6 messages + current memory
        MA->>M: set_memory / delete_memory (profile, preferences, people, projects, routines)
    end
    opt context > 0.6 × 75k tokens
        LC->>OR: summarisation (grok-4.20, custom prompt)
        LC->>M: store checkpoint, keep last 20 turns
    end
```

---

## 3. Deployables and import rules

One Python package (`src/alaska/`), four container images, each installing only its
own extra (`uv sync --extra notes-mcp` / `geolocation-mcp` / `space-mcp` / `digest`).

```mermaid
flowchart LR
    subgraph img1["notes-mcp image<br/>extra: notes-mcp (mcp)"]
        SRV["notes_mcp/server.py<br/>FastMCP wiring, /health"]
        STORE["notes_mcp/notes.py<br/>NotesStore (pure logic)"]
    end

    subgraph img2["digest image<br/>extra: digest (pymongo, httpx, tiktoken)"]
        CLI["digest/__main__.py<br/>CLI, Healthchecks, usage log"]
        PIPE["digest/pipeline.py<br/>Digester (orchestration)"]
        NOWCMD["now command<br/>(every 10 min)"]
        ORC["digest/openrouter.py<br/>retries, usage, spend"]
        PROMPTS["digest/prompts/*.md"]
    end

    subgraph img3["geolocation-mcp image<br/>extra: geolocation-mcp (mcp, httpx)"]
        CSRV["geolocation_mcp/server.py<br/>tools"]
    end

    subgraph ctxlib["context/ (library: httpx only)"]
        HOME["home.py<br/>persona Home: line"]
        GEO["geo.py<br/>place → coords + timezone"]
        CLOCK["clock.py<br/>local time (pure)"]
        WX["weather.py<br/>Open-Meteo fetch + format"]
        NOW["now.py<br/>the now memory value"]
    end

    subgraph img4["space-mcp image<br/>extra: space-mcp (mcp, pymongo, pyyaml, tiktoken)"]
        SSRV["space_mcp/server.py<br/>tools, memory sync"]
    end

    subgraph spacelib["space/ (library)"]
        SSTATE["state.py<br/>tree + changes + render (pure)"]
        SDEF["default.py<br/>persona YAML block"]
        SSTORE["store.py<br/>state.json · history.jsonl"]
    end

    subgraph lc["librechat/"]
        DB["db.py<br/>ALL LibreChat schema knowledge<br/>+ set_memory()"]
    end

    COMMON["common/<br/>settings · logging · notes_paths<br/>markdown · healthchecks · mcp_app"]

    SRV --> STORE --> COMMON
    CSRV --> HOME & GEO & CLOCK & WX
    CLI --> NOWCMD --> NOW & HOME
    NOWCMD --> DB
    CLI --> DB
    NOW --> GEO & CLOCK & WX
    SSRV --> SSTORE & SDEF & DB
    SSTORE --> SSTATE
    SDEF --> SSTATE
    SSRV --> COMMON
    CSRV --> COMMON
    CLI --> PIPE & DB & ORC
    PIPE --> PROMPTS
    PIPE --> COMMON
    CLI --> COMMON

    STORE -. "never imports" .-x PIPE
```

**Hard rules**

| Rule | Why |
|---|---|
| Only `librechat/db.py` knows LibreChat's Mongo schema | It's the one thing that breaks on a LibreChat upgrade. Its docstring lists every field relied on, and `tests/test_librechat_db.py` pins them. |
| Only two `LibreChatDB` methods write to Mongo | `set_memory`, one isolated, clearly commented function shared by the digest (`yesterday`, `this_week`, `now`) and space-mcp (`space`); and `prefix_titles_with_date`, which the scheduler uses to start chat titles with their date (LibreChat can't do that itself). The Mongo roles enforce it: insert/update on `memoryentries`, update (no insert or delete) on `conversations` for the digest user only, read-only elsewhere. |
| Each job-owned memory key has exactly one writer | `yesterday`/`this_week` the nightly digest, `now` the 10-minute refresher, `space` space-mcp. The memory agent is told never to touch them. |
| The space is a schemaless tree; changes are `"path = value"` strings | "Any space, any attributes". A flat `list[str]` tool schema works with every provider; nested-object or union schemas don't, reliably. |
| The persona's YAML is parsed with YAML 1.2 booleans | So `radio: off` stays the word "off" rather than becoming `false`. |
| `notes_mcp` never imports `digest`; MCP servers never import `digest` | Keeps each always-on server's image down to its own extra, and the notes server free of anything that writes. |
| `notes_mcp` and `geolocation_mcp` stay separate servers | Notes are private data on a network with no route out; weather needs the internet. Merging them would put the notes container on the egress network. |
| The persona never contains the date or time, nor LibreChat's `{{current_datetime}}`-style variables | The persona is the cache-marked prefix of every prompt. LibreChat (v0.8.9 `agents/initialize.ts`) moves instructions containing a time variable *wholesale* into the uncached dynamic tail. Live context goes in the `now` memory entry instead, which LibreChat already places in that tail. |
| The home location is read from the persona file | One place to set it: the model reads `Home:` in its instructions; `context/home.py` parses the same line for the refresher and the tools (`ALASKA_HOME_LOCATION` overrides). `tests/test_now.py` fails if the line stops parsing. |
| Note paths are built only by `common/notes_paths.py`, from parsed `date` / `IsoWeek` values | Caller strings are never joined onto `notes_dir`, so path traversal can't happen. `NotesStore._read` also refuses anything resolving outside the notes directory, such as a symlink. |
| Every per-user path is built only by `common/user_paths.py`, from `parse_user_email`'s output | Same rule, extended with the user dimension: `notes/<email>`, `space/<email>`, `persona/<email>.md` are never built from an unvalidated caller string. |
| Every `notes-mcp`/`geolocation-mcp`/`space-mcp` tool fails closed without a valid `X-Alaska-User-Email` header | `common/mcp_app.py:caller_email` is the one place identity enters any of these servers. There is no default user: a missing or malformed header is a plain `"error: ..."` string, never silently someone else's data. |
| `pipeline.py` talks to the DB and the model only through `Protocol`s | Tests drive the whole pipeline with fakes. |
| No `print()`; JSON logs only (`common/logging.py`) | `docker compose logs … \| jq`. |

---

## 4. The digest pipeline

The `scheduler` service runs this for every day not yet digested (yesterday, plus any
days missed while the Mac slept; at most 7 back), once local time is past 03:00. It
saves progress per day and retries failures after 30 minutes
(`digest/scheduler.py`). `alaska-digest run` does the same for one day, by hand:

```mermaid
flowchart TD
    START(["run(day)"]) --> HCS["ping /start"]
    HCS --> Q["LibreChatDB.conversations_between<br/>user = owner, day_bounds(day),<br/>isTemporary ≠ true"]
    Q --> EMPTY{"any messages?"}
    EMPTY -- no --> SKIP["log 'skipping'"]
    EMPTY -- yes --> RENDER["render transcript<br/>(local HH:MM, Owner / ALASKA,<br/>text only, ≤4k chars/msg, ≤400k total)"]
    RENDER --> LLM1["LLM: daily_digest.md"]
    LLM1 --> WD["write daily/YYYY-MM-DD.md<br/>(our front matter + sections, atomic)"]
    WD --> INBOX["upsert '## YYYY-MM-DD' in inbox.md<br/>from 'New facts' (skip 'None')"]
    SKIP --> SUN
    INBOX --> SUN{"day is Sunday?"}
    SUN -- yes --> WK["LLM: weekly_digest.md over that ISO week's dailies<br/>→ weekly/YYYY-Www.md"]
    SUN -- no --> MEM
    WK --> MEM["LLM: memory_refresh.md ×2<br/>yesterday ≤150 words · this_week ≤200 words<br/>(each prefixed with its dates)"]
    MEM --> SET["LibreChatDB.set_memory ×2<br/>(o200k tokenCount, upsert)"]
    SET --> LIMIT{"total memory ><br/>tokenLimit?"}
    LIMIT -- yes --> WARN["log warning: prune in UI"]
    LIMIT -- no --> DONE
    WARN --> DONE(["log usage + cost + key spend<br/>ping success"])
    Q -. "any exception" .-> FAIL(["ping /fail, exit 1"])
```

Re-running any step is safe: files are overwritten atomically, the inbox section
for a date is replaced rather than appended, and memory writes are upserts.

`this_week` covers the ISO week *containing `day`*. On Monday morning it therefore
summarises the week that just ended, labelled with its dates, until Monday's own
chats are digested on Tuesday morning.

---

## 5. Data formats

Every path below is per user: `notes/<email>/...`, `space/<email>/...`,
`persona/<email>.md`, built only from a `parse_user_email`-validated email
(`common/user_paths.py`) — never from a shared, flat tree.

### Daily note: `daily/YYYY-MM-DD.md`

Front matter is written by the job, not the model, so it's always well-formed:

```markdown
---
date: 2026-11-26
type: daily
conversations: 3
---
## Summary
## Events and topics
## Decisions
## Open loops / to-dos
## New facts about the owner
```

### Weekly note: `weekly/YYYY-Www.md`

Front matter `week`, `type: weekly`, `days`, then the same sections plus `## Themes`
after the summary.

### Inbox: `inbox.md`

A header explaining what it is, then one `## YYYY-MM-DD` section per digested day
with candidate facts. The notes server exposes it via `get_inbox`. Nothing in it
reaches memory until the owner confirms it in chat or adds it in the UI.

### Memory entries (LibreChat `memoryentries`, v0.8.9)

| Field | Value written by the job |
|---|---|
| `userId` | that user's `users._id` (looked up by their email: `LibreChatDB.user_id`) |
| `key` | `yesterday` or `this_week` |
| `value` | e.g. `Thu 26 Nov 2026: The owner…` / `Week 2026-W48 (Mon 23 Nov–Thu 26 Nov 2026): …` |
| `tokenCount` | `len(tiktoken o200k_base.encode(value))`, as LibreChat's `countTokens` |
| `agentId` | `null`, the shared personal pool every agent sees |
| `updated_at` | now (UTC) |

---

## 6. Time rules

- **Everything is Europe/London** (`ALASKA_TIMEZONE`). A day runs from local midnight
  to local midnight, computed with `zoneinfo`, so the clocks-change days are 23 and
  25 hours long. Mongo is queried in UTC.
- **Weeks are ISO 8601** (Monday–Sunday, `YYYY-Www`). 1 Jan 2027 is in `2026-W53`.
- **"Yesterday"** for the job means yesterday in London at the moment it runs. The
  scheduler computes this inside its container (`TZ` and `ALASKA_TIMEZONE`), so the
  Mac's own timezone doesn't matter. It digests once local time is past 03:00; if
  the Mac was asleep then, it does so when the Mac next wakes.
- **Notes cover up to yesterday.** Today exists only in the chat and in LibreChat's
  database until tonight's run.

---

## 7. Security model

| Concern | Control |
|---|---|
| Public exposure | None: no port forwarding, no Funnel. LibreChat binds `127.0.0.1:3080`; Tailscale Serve is the only way in. A Tailscale ACL limits access to the owner's devices. |
| Accounts | Registration closed once the owner and any other users have signed up. Strong, unique password per account. No social login, no password reset. Reachable only from your own tailnet devices. Multi-user: every registered account gets its own full ALASKA automatically (notes, space, memory, persona) — closed registration is the only gate on who that is. |
| Multi-user isolation | Every `notes-mcp`/`geolocation-mcp`/`space-mcp` tool call is scoped by the `X-Alaska-User-Email` header LibreChat forwards (`{{LIBRECHAT_USER_EMAIL}}`, refreshed before each call; `requiresOAuth: false` set alongside it in `librechat.yaml`). `common/mcp_app.py:caller_email` validates it and is the one place identity enters any of these servers; a missing or malformed header fails the call, with no default user to fall back to. All three servers stay on the internal Docker network only, so this header can't be forged from outside it. |
| Mongo | Auth on. Not published, and on the internal network only. Four least-privilege users (`mongo/init/01-create-users.js`): `librechat` (readWrite on the app DB), `alaska_digest` (find on the app DB, insert/update on `memoryentries`), `alaska_space` (find on `users`, find/insert/update on `memoryentries`), `alaska_backup` (the built-in `backup` role). These grants are per-collection, not per-user-document — Mongo has no document-level RBAC — so the actual per-user boundary is enforced in application code, keyed by the email LibreChat forwards or the digest discovers (`LibreChatDB.all_user_emails`), not by these roles. |
| Containers | ALASKA's containers run as a non-root uid with `read_only: true`, `cap_drop: ALL` and `no-new-privileges`. They get only the env vars they need, never the whole `.env`. notes-mcp mounts the notes root read-only (one subdirectory per user). geolocation-mcp holds no data and mounts only `persona/` read-only (one `<email>.md` per user, for each one's home location); it sends Open-Meteo only a place name or coordinates. space-mcp has no internet; it mounts `persona/` read-only and `/data/space` read-write (again, one subdirectory per user). |
| Secrets and personal data | `.env` and every `persona/<email>.md` are git-ignored; `.env` is mode 600. Only the public-safe `persona-template.md` is committed. gitleaks runs in CI. `.claude/settings.json` denies Claude Code reads of `persona/*@*.md` (every per-user persona file necessarily contains `@`) as well as the legacy `persona/persona.md`. |
| Backups | Daily Mongo dumps on the Mac (`mongo-dump` service) only. No off-site backup out of the box, and no cloud credentials of any kind on the Mac or in CI; set up your own off-site backup if you want one. |
| Sensitive identifiers | Every prompt (persona, memory agent, summariser, digest, refresh) forbids storing them and tells the model to redact. |
| Spend | Separate OpenRouter keys for chat and digest, each with a monthly limit. The digest logs month-to-date spend. |

---

## 8. Where to find things

| I want to… | Look at |
|---|---|
| Correct or delete what ALASKA remembers | README → "Editing your agent's memory" (notes are files under `ALASKA_DATA_ROOT_DIR/notes/<your-email>`; facts in the Memories panel) |
| Change a user's personality | Their private `persona/<email>.md` (git-ignored; from `persona-template.md`), then paste it into their agent's Instructions: README → "Updating your agent's persona" |
| Improve the persona for everyone | `persona/persona-template.md` (committed, so keep it public-safe), then merge into each user's copy by hand |
| Add another user | README → "Adding another user" |
| Change how MCP calls are scoped per user | `common/mcp_app.py:caller_email` (reads `X-Alaska-User-Email`), `common/user_paths.py` (validates the email, builds its path); `librechat.yaml`'s `mcpServers.*.headers` |
| Change which users get a digest/space/persona at all | `src/alaska/librechat/db.py:all_user_emails` (reads LibreChat's `users` collection) — there's no separate allow-list; closed registration is the actual gate |
| Change models | `librechat.yaml` (`endpoints`, `memory.agent`, `summarization`) and the agent; `ALASKA_DIGEST_MODEL` |
| Change what memory may hold | `librechat.yaml` `memory.validKeys` and `memory.agent.instructions` |
| Change how long chats are summarised | `librechat.yaml` `summarization` and the agent's *Max context tokens* |
| Change the digest wording | `src/alaska/digest/prompts/*.md` |
| Fix the job after a LibreChat upgrade | `src/alaska/librechat/db.py`, `tests/test_librechat_db.py` |
| Change a user's default space | The YAML under "# Your space" in their `persona/<email>.md` (re-paste into their agent; no restart needed — the live space re-baselines to it lazily, on their next call) |
| Change how the space is stored or rendered | `src/alaska/space/` (`state.py` pure logic, `store.py` persistence, `default.py` persona parsing); size cap `ALASKA_SPACE_MAX_CHARS` |
| Add an MCP tool | Logic and tests in the server's own module (`notes_mcp/notes.py`, `geolocation_mcp/*.py`), then the `@mcp.tool()` wrapper in its `server.py` |
| Change a user's location | Their `persona/<email>.md` → "Where you are" → *Home*; re-paste into their agent (or set `ALASKA_HOME_LOCATION` temporarily, which overrides every user's home at once) |
| Change what's always in context about "now" | `src/alaska/context/now.py` and `weather.py:format_brief` (keep it small: it's in every request); refresh interval in `digest/scheduler.py` |
| Change weather units | `ALASKA_TEMPERATURE_UNIT`, `ALASKA_WIND_SPEED_UNIT` in `.env` |
| Change the schedule | `digest/scheduler.py` (intervals) and `ALASKA_DIGEST_AFTER_HOUR`; the `scheduler` service in `docker-compose.override.yml` |
| Restore from backup | `ops/restore.md` |
