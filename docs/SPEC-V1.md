# ALASKA: Architecture Specification

A LibreChat instance on a local machine over Tailscale.

> The original build spec for ALASKA, kept verbatim for reference. Where the build
> deliberately differs, [`../CHANGELOG.md`](../CHANGELOG.md) says how and why;
> the README and code are authoritative.

## 0. Instructions to the developer agent

- Build exactly what is described here. Prefer configuration over custom code. Custom code is limited to the **notes MCP server**, the **nightly digest job**, and **backup/ops scripts**.
- LibreChat's config schema and features change quickly. **Verify every `librechat.yaml` key and feature against the docs for the version you install** (https://www.librechat.ai/docs). Treat the config snippets here as indicative, not authoritative.
- Pin all container image versions. Keep everything in one private git repo.
- Ask the owner only if a decision in section 14 blocks you. Otherwise choose the default stated and note it in the README.

## 1. Goal

A single-user personal assistant that feels like continuously texting one consistent character, with:

1. A preset personality and characteristics (persona).
2. Daily session memory: each day behaves like a fresh chat, but the assistant can recall yesterday and last week.
3. An accumulating long-term memory of the owner, editable by the owner.
4. Efficient handling of very long chats (knows when and what to summarise).
5. Web search.
6. Image understanding. Video understanding is a phase-2 item.
7. Reachable from the owner's phone and laptops from anywhere, with no public internet exposure.

Out of scope for v1: executing actions, repo access, Telegram/WhatsApp front end, multi-user support.

## 2. Key decisions (already made)

| Area | Decision |
|---|---|
| Chat framework | LibreChat, self-hosted, Docker Compose |
| LLM access | OpenRouter (custom endpoint in LibreChat) |
| Hosting | Always-on local machine (Ubuntu Server), no cloud VM |
| Remote access | Tailscale (`tailscale serve` for HTTPS on the tailnet). No port forwarding, no public exposure |
| Long-term facts | LibreChat's built-in User Memory (key/value), editable in the UI |
| Episodic memory | Markdown daily and weekly digests, generated nightly, served by a small custom MCP server |
| Backups | Encrypted nightly backup to S3 |
| Timezone | Europe/London for all day/week boundaries |

## 3. Architecture

```
Phone / laptop (Tailscale app, PWA)
        │ WireGuard tunnel
        ▼
Home machine (Tailscale node)
 ├─ tailscale serve  → https://<host>.<tailnet>.ts.net → LibreChat :3080
 ├─ Docker Compose
 │   ├─ librechat (api)
 │   ├─ mongodb
 │   ├─ notes-mcp   (custom, reads /data/notes)
 │   └─ (optional later: meilisearch, rag_api + vectordb)
 ├─ /data/notes/{daily,weekly}/   markdown digests (git-ignored, backed up)
 ├─ cron (host or container)
 │   ├─ digest job   (nightly ~03:00 Europe/London)
 │   ├─ weekly rollup (Sunday, after the nightly digest)
 │   └─ backup job   (nightly ~03:30)
 └─ outbound only → OpenRouter
```

## 4. Repository layout

```
assistant/
├─ README.md
├─ docker-compose.yml            # base from LibreChat's official compose, pinned
├─ docker-compose.override.yml   # notes-mcp, volumes, restart policies
├─ .env.example                  # never commit .env
├─ librechat.yaml
├─ persona/
│   └─ persona.md                # system prompt for the agent
├─ notes-mcp/
│   ├─ Dockerfile
│   ├─ pyproject.toml
│   └─ server.py
├─ digest/
│   ├─ Dockerfile
│   ├─ digest.py                 # nightly + weekly
│   └─ prompts/
│       ├─ daily_digest.md
│       ├─ weekly_digest.md
│       └─ memory_refresh.md
├─ ops/
│   ├─ backup.sh
│   ├─ restore.md
│   ├─ crontab
│   └─ healthchecks.md
└─ tests/
```

## 5. LibreChat configuration

### 5.1 Endpoint
- Add OpenRouter as a custom endpoint in `librechat.yaml` (`endpoints.custom`), base URL `https://openrouter.ai/api/v1`, API key via env var.
- Fetch the model list or pin specific models. Define model roles:
  - **CHAT_MODEL**: a strong, multimodal, tool-calling model. Choose a current model with good image support. For phase-2 video, prefer a Gemini-family model.
  - **MEMORY_MODEL**: cheap and fast, used by LibreChat's memory agent.
  - **DIGEST_MODEL**: cheap with a long context, used by the nightly job (called directly via the OpenRouter API, not through LibreChat).
- Pick current models at build time. Record the choices and reasoning in the README.

### 5.2 Agent (the assistant)
- Create one Agent with:
  - Instructions = contents of `persona/persona.md`.
  - Model = CHAT_MODEL.
  - Tools: the notes MCP server, web search (see 5.5), and the memory capability.
- Make it the default so that opening a new chat uses it.
- Keep the persona and any injected memory at the very start of the prompt and stable between calls, to benefit from provider prompt caching.

### 5.3 Memory (long-term facts)
- Enable `memory` in `librechat.yaml`. Use a dedicated memory agent with MEMORY_MODEL.
- Restrict keys with `validKeys`. Suggested: `profile`, `preferences`, `people`, `projects`, `routines`, `yesterday`, `this_week`.
  - `yesterday` and `this_week` are written by the nightly job (section 7), not by the model.
  - All others are updated by the memory agent or edited by the owner in the UI.
- Set a token limit for memory so it cannot bloat every request. Target ≤ 2,000 tokens total.
- Enable the user toggle (`personalize: true`).

### 5.4 Long-chat handling
- Enable and configure LibreChat's context summarisation (check the current `summarization` options, e.g. a retain-recent-turns setting). Target behaviour:
  - Trigger summarisation when the context passes about 60% of the model's window, or about 40–50k tokens, whichever is smaller.
  - Always keep the last 15–20 turns verbatim.
  - The summary prompt must preserve decisions, commitments, open loops, and stated facts, and drop pleasantries and tool noise.
- If the installed version lacks this feature, fall back to: token-limited history truncation, plus the digest and memory pipeline carrying durable information. Document the limitation.
- Operating guidance (put in README): start a fresh chat each morning, or at least weekly. The chat is working memory. The notes and memory are the source of truth.

### 5.5 Web search
- Phase 1 (least infrastructure): use OpenRouter's built-in web search (the `:online` model suffix or the web plugin; check current OpenRouter docs) on the chat model or as a separate "search" model preset.
- Fallback: LibreChat's built-in web search tool with a provider (Serper or SearXNG) plus a scraper/reranker as required by the current docs.
- Acceptance: the assistant can answer "what's the latest on X?" with sources.

### 5.6 Files, images, video
- Enable file uploads with image support for the chat model.
- **Phase 2 spike for video**, in order of preference:
  1. A native video input via the model/endpoint if OpenRouter and LibreChat support it for the chosen model.
  2. Otherwise, a small `media-mcp` tool: takes a video file, uses `ffmpeg` to extract a frame every 1–2 s (cap at ~30 frames), optionally transcribes the audio with a Whisper-class model, and returns frames and transcript to the model.
- Document which path was chosen and its limits.

### 5.7 Security-related config
- Disable open registration (`ALLOW_REGISTRATION=false`) after creating the owner account.
- Strong, unique password; enable 2FA if the installed version supports it.
- Generate fresh `CREDS_KEY`, `CREDS_IV`, `JWT_SECRET`, `JWT_REFRESH_SECRET`. Store only in `.env` (mode 600), never in git.
- Bind LibreChat to localhost or the Docker network only. Tailscale Serve is the only way in.

## 6. Persona (`persona/persona.md`)

Write a first draft with these sections, then ask the owner to review it:

- **Identity**: name, role (personal assistant and sparring partner), voice and tone (concise, warm, direct, dry humour where appropriate; British English).
- **Behaviour rules**: lead with the answer; ask at most one clarifying question; say when unsure; don't flatter; flag risks and disagreements plainly.
- **Memory protocol**:
  - Treat the injected memory as context about the owner. Use it only when it changes the answer.
  - Before answering anything about past events ("yesterday", "last week", "what did we decide about X"), call the notes tools.
  - When the owner states a durable fact or preference, record it via the memory capability.
- **Search protocol**: search for anything time-sensitive or uncertain, and cite sources.
- **Formatting**: short replies by default, since the owner is usually on a phone. Prose by default; lists only when scanning helps.
- **Boundaries**: no storing of sensitive identifiers (ID numbers, card or account numbers).

## 7. Nightly digest job (`digest/digest.py`)

Runs in its own container or on the host with cron. Python 3.12.

### 7.1 Inputs and outputs
- Input: LibreChat's Mongo database (read-only credentials). Read conversations and messages whose `createdAt` falls inside the target day (Europe/London, midnight to midnight).
  - **Inspect the actual collection and field names of the installed LibreChat version** (messages, conversations, memories). Do not assume schema names.
- Output files:
  - `/data/notes/daily/YYYY-MM-DD.md`
  - `/data/notes/weekly/YYYY-Www.md` (ISO week)
- Idempotent: re-running a day overwrites that day's file. Skip with a log line if there were no messages.

### 7.2 Daily digest format
```markdown
---
date: 2026-11-26
type: daily
conversations: 3
---
## Summary
2–5 sentence overview.

## Events and topics
- ...

## Decisions
- ...

## Open loops / to-dos
- ...

## New facts about the owner
- ...  (candidates for long-term memory; mark uncertain ones with "(unconfirmed)")
```

Prompt rules (`prompts/daily_digest.md`): be factual; do not invent; prefer specifics (names, numbers, dates); keep under about 600 words; do not include sensitive identifiers.

### 7.3 Weekly rollup
- Sunday night, after the daily digest: read that ISO week's dailies and produce a weekly note with the same sections plus "Themes", capped at about 500 words.

### 7.4 Memory refresh
- After generating the digests, update LibreChat memory entries:
  - `yesterday` = a ≤150-word version of the latest daily digest.
  - `this_week` = a ≤200-word running summary of the current week so far.
  - Optionally propose long-term facts: append candidates to `/data/notes/inbox.md` for the owner to approve. **Do not auto-write durable facts into `profile`, `preferences`, `people` or `projects`** without owner review in v1.
- Implementation: prefer LibreChat's supported API or interface for writing memory. If none exists, write to the memories collection in Mongo, matching the schema exactly (including token counts). Isolate this in one function with a clear comment, so it is easy to fix after an upgrade.
- Fallback if memory writes are not feasible: skip the refresh. The persona instructs the model to call `get_day(yesterday)` and `get_week(this)` at the start of a new conversation.

### 7.5 Operations
- Config via env vars: `OPENROUTER_API_KEY`, `DIGEST_MODEL`, `MONGO_URI`, `NOTES_DIR`, `TZ=Europe/London`.
- Retry with backoff on API errors. Exit non-zero on failure.
- Ping a Healthchecks.io URL on success (`HC_PING_URL`), and `/fail` on error.
- Log token usage and cost per run.

## 8. Notes MCP server (`notes-mcp/server.py`)

- Python with the official MCP SDK (FastMCP or equivalent). Transport: whichever LibreChat supports in the installed version (streamable HTTP or SSE), reachable only on the Docker network. Register it under `mcpServers` in `librechat.yaml`.
- Mount `/data/notes` **read-only**.
- Tools:
  - `get_day(date: str)`: returns the daily digest for `YYYY-MM-DD`, or "no notes".
  - `get_week(week: str)`: `YYYY-Www` or `"this"` or `"last"`; returns the weekly note, or the concatenated dailies if the weekly is not yet written.
  - `list_recent(n: int = 14)`: lists available dates with the first line of each summary.
  - `search_notes(query: str, limit: int = 5)`: case-insensitive keyword search across all notes, returning filename, date and snippet. Start with ripgrep-style search. An embedding search is optional later.
- Validate the date and week formats, and prevent path traversal.
- Return concise text. Cap output at about 2,000 tokens per call.
- Include unit tests with fixture notes.

## 9. Docker Compose notes

- Start from LibreChat's official `docker-compose.yml` for the pinned release. Apply changes via `docker-compose.override.yml`.
- Services: `api` (LibreChat), `mongodb`, `notes-mcp`. Skip Meilisearch and RAG initially. Enable later only if needed.
- Every service: `restart: unless-stopped`.
- Volumes:
  - Mongo data: `/data/mongo`
  - LibreChat uploads/images/logs: `/data/librechat`
  - Notes: `/data/notes`
- Healthchecks on `api` and `notes-mcp`.
- Mongo not published to the host network. Do not expose any port except LibreChat on `127.0.0.1:3080`.
- Mongo auth enabled with a dedicated read-only user for the digest job.

## 10. Remote access (Tailscale)

1. Install Tailscale on the host and on the owner's phone and laptops.
2. On the host: `tailscale up`, and disable key expiry for this node in the admin console.
3. Enable MagicDNS and HTTPS certificates in the Tailscale admin console.
4. `tailscale serve --bg 3080` (check the current CLI syntax) to publish `https://<host>.<tailnet>.ts.net`.
5. Do **not** use Tailscale Funnel. The service must stay private.
6. ACLs: only the owner's devices may reach the host.
7. On the phone: open the URL and add it to the home screen (PWA).

## 11. Host machine setup

- Ubuntu Server LTS, Docker and the Compose plugin, `unattended-upgrades`.
- BIOS: power on after AC loss. Set a static LAN IP or DHCP reservation. Optional: a small UPS.
- Firewall (ufw): deny all inbound except SSH from the tailnet interface or the LAN, if SSH is wanted.
- Time zone set to Europe/London, with NTP enabled.
- A systemd unit or `docker compose up -d` on boot, so the stack starts after reboot.

## 12. Backups and recovery

- `ops/backup.sh` nightly (about 03:30):
  1. `mongodump` (gzip archive).
  2. Archive `/data/notes`, `librechat.yaml`, `persona/`, and `.env` (encrypted only).
  3. Encrypt with restic, or age/gpg, and upload to an S3 bucket (versioned, private, with a lifecycle rule, for example 90 days).
  4. Ping the Healthchecks URL.
- IAM: a dedicated user or role with `PutObject` and `ListBucket` on that bucket only.
- `ops/restore.md`: step-by-step restore onto a fresh machine. **Test a restore end to end once** and record it in the README.
- Everything except secrets and data lives in git, so a rebuild takes minutes.

## 13. Cost and safety controls

- Set a monthly spend limit on the OpenRouter key.
- Use cheap models for memory and digest. Keep prompts stable for caching.
- Log monthly spend in the digest job output.
- Never store government IDs, card or bank numbers, or similar identifiers in notes or memory. The digest prompts must explicitly exclude them.

## 14. Open questions (defaults in brackets)

1. Assistant name and personality details [draft one and let the owner edit].
2. Which models for CHAT, MEMORY and DIGEST [choose current good-value options, record in README].
3. Is video required in v1? [No. Phase 2].
4. Mongo memory schema and whether a supported memory write API exists [inspect the installed version, use the fallback in 7.4 if needed].
5. Does the installed LibreChat version support summarisation settings as described? [verify, fall back as in 5.4].
6. Backup tool: restic vs age+aws-cli [restic].

## 15. Build phases and acceptance criteria

### Phase 1: Core chat (local)
- LibreChat + Mongo up via Compose, OpenRouter endpoint working, registration disabled.
- Agent with persona is the default; image upload works; web search returns cited answers.
- **Accept**: a new chat answers in the persona's voice, describes an uploaded image, and answers a current-events question with sources.

### Phase 2: Memory
- Memory enabled with `validKeys`. Summarisation configured.
- **Accept**: telling the assistant a preference stores it in memory; a new chat uses it. The owner can edit and delete entries in the UI. A long test conversation (≈100 turns) gets summarised without losing earlier decisions.

### Phase 3: Episodic recall
- Notes MCP server and the digest job working, with memory refresh (or the fallback).
- **Accept**: after a seeded day of conversations, `digest.py` creates the daily note. In a new chat the next day, "what did we talk about yesterday?" is answered correctly. After a week, "what happened last week?" is answered from the weekly note.

### Phase 4: Remote access
- Tailscale Serve working. PWA installed on the phone.
- **Accept**: from mobile data, with the home Wi-Fi off, the assistant is usable. The URL is unreachable from a device that is not on the tailnet.

### Phase 5: Operations
- Backups to S3, restore tested, Healthchecks pinging, reboot test (power-cycle the host; the stack returns without manual steps).
- **Accept**: restore documented and verified. A forced digest failure triggers a Healthchecks alert.

### Phase 6 (optional): Video
- Spike per 5.6. Document the result and limits.

## 16. Deliverables

- The repo as laid out in section 4, with a README covering setup, upgrade steps (including re-checking the memory write function in 7.4 after any LibreChat upgrade), and the day-to-day usage guidance: a fresh chat each morning, and edit memory in the UI.
- A short `CHANGELOG` of deviations from this spec and why.
