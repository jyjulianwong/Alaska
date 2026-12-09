# CHANGELOG

The repo isn't versioned; entries are dated.

## 2026-12-09: "context" MCP renamed to "geolocation"

The server giving the assistant local time and weather was called `context` —
confusing next to the `context/` library it's built on (shared with the `now`
memory refresher) and next to "context" meaning the model's prompt/token
context elsewhere in `librechat.yaml`. Renamed everywhere except the
`@mcp.tool()` tool names themselves (`get_local_time`, `get_weather`), which
didn't need to change: `src/alaska/context_mcp/` → `geolocation_mcp/`,
`docker/context-mcp.Dockerfile` → `geolocation-mcp.Dockerfile`, the
`context-mcp` Compose service/image/container → `geolocation-mcp`, the
`context_mcp_host`/`context_mcp_port` settings (and so their
`ALASKA_CONTEXT_MCP_*` env vars) → `geolocation_mcp_host`/`geolocation_mcp_port`
(`ALASKA_GEOLOCATION_MCP_*`), the `context-mcp` extra in `pyproject.toml` →
`geolocation-mcp`, and the `alaska-context-mcp` script → `alaska-geolocation-mcp`.
In `librechat.yaml`, the `mcpServers.context` entry is now
`mcpServers.geolocation`, titled "ALASKA Geolocation". The shared `context/`
library (geocoding, clock, weather, home — also used by the `now` refresher)
keeps its name: it isn't specific to this one server.

## 2026-12-08: multi-user support

Deviates from spec §1 ("Out of scope for v1: … multi-user support") and from
`CLAUDE.md`'s "single-user personal assistant" framing — the owner asked for full
multi-user support: several people, each with their own persona, home location,
episodic notes, space and LibreChat memory, with one user never able to reach
another's data. Chosen design: one shared set of containers, not N stacks per
user.

- **Isolation mechanism:** LibreChat forwards the authenticated caller's email on
  every MCP tool call via a static header (`X-Alaska-User-Email: '{{LIBRECHAT_USER_EMAIL}}'`
  in `librechat.yaml`, refreshed before each call; `requiresOAuth: false` is
  required alongside a static `headers` block or LibreChat's OAuth
  auto-detection misclassifies the server). Every `notes-mcp`/`context-mcp`/
  `space-mcp` tool reads it via `common/mcp_app.py:caller_email` and fails the
  call outright — a plain `"error: ..."` string, never a default user — if it's
  missing or isn't a plausible email. This was verified against LibreChat's
  current docs and a frozen v0.8.7 snapshot, not a v0.8.9-specific page; smoke-test
  against the real pinned image before relying on it (README → "Adding another
  user" → Check).
- **User registry:** auto-discovered from LibreChat's own `users` collection
  (`LibreChatDB.all_user_emails`, new). No separate allow-list: closed
  registration (`ALLOW_REGISTRATION=false`) is the actual, owner-controlled gate
  on who gets a full ALASKA.
- **Per-user data layout**, all keyed by a validated email
  (`common/user_paths.py`, mirroring `common/notes_paths.py`'s "never join a
  caller string onto a path" rule): `notes/<email>/{daily,weekly,inbox.md}`,
  `space/<email>/{state.json,history.jsonl}`, `persona/<email>.md`. The owner's
  existing single-user deployment was moved into this shape with a one-off
  `ops/migrate_to_multi_user.sh`, deleted once the migration was done and
  verified — see git history if it's ever needed again.
- **`ALASKA_OWNER_EMAIL` renamed to `ALASKA_AGENT_OWNER_EMAIL`**, and its meaning
  narrowed: it's no longer a privileged account, just the default `--user` for
  manual `alaska-digest` commands.
- **`LibreChatDB`** (`librechat/db.py`): `owner_id` → `user_id`,
  `OwnerNotFoundError` → `UserNotFoundError`, plus the new `all_user_emails`
  (read-only; no Mongo role change needed — `alaska_digest`'s existing `find` on
  `{collection: ""}` and `alaska_space`'s `find` on `users` already covered this).
  `Digester` and `Scheduler` both lost their single cached owner/state and now
  take (or discover) an email per call; the scheduler tracks catch-up/retry state
  per user, in a `.schedule-state.json` now keyed by email, so one user's failure
  never blocks another's job in the same tick.
- **Caught in review:** `.claude/settings.json` denied reads of the fixed path
  `persona/persona.md` so Claude Code could never see the owner's private
  persona. Renaming that file to `persona/<email>.md` would have silently
  defeated that deny rule (an unpredictable filename it can't match). Fixed by
  denying `persona/*@*.md` instead — matches every per-user persona file (an
  email always contains `@`) without matching `persona-template.md`.

## 2026-12-08: mobile top bar no longer shifts ~1.5px when the drawer opens

Not a spec deviation; a cosmetic fix to stock LibreChat v0.8.9 behaviour
(reproduced in Safari as well as the PWA, so not caused by `alaska-mobile.js`).
Cause, from the pinned image's source: the chat header
(`components/Chat/Header.tsx`) is `h-[3.25rem]` with no border, but the mobile
drawer's own header that covers it when the menu opens
(`UnifiedSidebar/mobile/Header.tsx`) is `h-14` (3.5rem) plus a 1px `border-b`, so
the sidebar button's centre moves from ~26px to ~27.5px.

- `ops/librechat-overrides/alaska-glass.css`: `#mobile-drawer > div:first-child
  { height: calc(3.25rem + 1px) }` (border-box, so the content box is exactly
  3.25rem and the border sits below it). Selected by the drawer's stable id
  (`MOBILE_DRAWER_ID`), not generated classes. Re-check both heights after a
  LibreChat upgrade and delete the rule if upstream aligns them.
- Not verified on a device by me; needs a hard refresh of the PWA.
- Gotcha hit while doing this: `alaska-glass.css` is a single-file bind mount,
  so replacing the file (an editor's rename-over) leaves the container on the
  deleted inode (404 for the CSS) until `docker restart LibreChat`. Edit these
  override files in place, or restart the `api` container afterwards.

## 2026-12-01: added a public GitHub Pages landing page

Not a deviation from `docs/SPEC-V1.md` (the spec covers the running assistant,
which stays Tailscale-only; this is a static marketing page about the
project, not a way to reach it). Added `site/` — a hand-written, dependency-free
HTML/CSS single page (no build step, no JS framework), using ui-ux-pro-max's
"Developer Tool / IDE" palette and "Developer Mono" (JetBrains Mono /
IBM Plex Sans) type pairing — introduces ALASKA product-wise (persona,
editable memory, recall, space) and architecture-wise (Docker Compose on the
owner's own Mac, Tailscale-only, nothing public). Deployed by
`.github/workflows/pages.yml`, matching this account's current GitHub Pages
convention (`actions/upload-pages-artifact` + `actions/deploy-pages`, as in
`LasagnaStack`/`Turtle-Quant-1`) rather than the older `peaceiris/actions-gh-pages`
branch-push mechanism used in `Market-Regime-Detector`'s client. No `mkdocs`
build step, since `site/` is already static HTML. Also missed on the first
pass, then added: `site/CNAME` (`alaska.jyjwong.com`) and the repo's Pages
`cname` setting (via the Pages API directly — committing the CNAME file
alone doesn't configure a custom domain on a `workflow`-build-type Pages
site, only on a legacy branch-based one), matching every other repo's
`<repo>.jyjwong.com` convention instead of the default
`jyjulianwong.github.io/Alaska` path. The Cloudflare DNS side is registered
in `Infrastructure-GitHub`'s `terraform/variables.tf`
(`pages_domain_repositories`), not here — see that repo's PR #10.

## 2026-11-30: removed AWS and off-site backup support

Deviates from spec 12 (off-site backup to S3) and the owner's account-wide
Terraform/OIDC convention. Off-site backup won't be supported out of the box
for other developers running this repo — that's on them to set up themselves,
so the codebase no longer carries AWS credentials, infrastructure or CI/CD for
it. Removed: `terraform/` (S3 backup bucket) and `terraform/bootstrap` (state
bucket, lock table, CI OIDC role), `scripts/bootstrap.sh`, `ops/backup.sh`,
`ops/restore.md`, `.github/workflows/deploy-terraform.yml`, and
`.env.backup`/`.env.backup.example` (the restic password file). Local backup is
unchanged: the `mongo-dump` service's daily dumps plus Time Machine. Stripped
the now-dead `RESTIC_PASSWORD` generation from `scripts/generate_secrets.sh`
and the dead `ALASKA_HC_BACKUP_PING_URL` mention from `ops/healthchecks.md`,
and updated README.md, ARCHITECTURE.md and CLAUDE.md to match. `docs/SPEC-V1.md`
is left as the original spec, unchanged.

## 2026-11-30: switched to Enterprise SaaS (Plus Jakarta Sans)

Owner wanted something more distinctive than Inter's body text without
reaching for mono/cyberpunk territory again. Switched to ui-ux-pro-max's
"Enterprise SaaS Mobile" pairing: Plus Jakarta Sans, single family, for both
`fontFamily` and `displayFontFamily` — Inter stays only as the fallback.
`monoFontFamily` is left unset this time (the pairing has no mono
recommendation), so code blocks fall back to LibreChat's own bundled default
rather than carrying over JetBrains Mono from the abandoned Web3/DeFi choice.
Google Fonts `<link>` updated to Plus Jakarta Sans's `ital,wght` axis
(400/500/600/700/800 upright + 400 italic). Verified live via the served
`deployment-theme-boot` JSON, same as every round before.

## 2026-11-30: Brutalist Raw didn't work out; switched to Web3/DeFi

All-monospace body text (Brutalist Raw, below) didn't read well in practice —
owner's call after trying it live. Switched to ui-ux-pro-max's "Web3/DeFi"
pairing: Space Grotesk for headings only, body text reverted to Inter
(LibreChat's own default — no font swap there at all this time), JetBrains
Mono scoped to `monoFontFamily` (code blocks/data only, not every message).
Google Fonts `<link>` in `ops/librechat-overrides/index.html` (and
`scripts/patch_librechat_index.sh`'s injection) updated to fetch only Space
Grotesk + JetBrains Mono — Inter needs no link, it's already bundled.
Verified live via the served `deployment-theme-boot` JSON, same as every
round before.

## 2026-11-30: swapped to "Brutalist Raw" (Space Mono, single-family)

Owner's choice after reviewing more ui-ux-pro-max font pairings in the
cyberpunk/HUD family. `interface.theme` `appearance.fontFamily`/
`displayFontFamily`/`monoFontFamily` (dark and light) now all set to Space
Mono — a deliberately all-monospace, single-family look (the pairing's own
notes: weights 400/700 only, no 500/600 — Google Fonts would silently fall
back to 400 for those, so the `<link>` only requests what exists).
`ops/librechat-overrides/index.html`'s Google Fonts `<link>` and
`scripts/patch_librechat_index.sh`'s injection both updated to match (same
preconnect + stylesheet pattern as the DM Sans/Space Grotesk link it
replaces). Verified live via the served `deployment-theme-boot` JSON, same as
before.

## 2026-11-30: a font pairing, and a full (not just large) shadow scale

The theme still looked close to stock after the previous entry (below): the
shadow/radius/glass work only touches dialogs, menus and a few large-surface
tokens, none of which are visible on the plain idle welcome screen — and
nothing had touched typography, still Inter everywhere.

- **Font**: `interface.theme` `appearance.fontFamily`/`displayFontFamily` set
  to DM Sans (body) / Space Grotesk (headings, dialog titles) — ui-ux-pro-max's
  "Tech Startup" pairing (AI products/SaaS/developer tools). The theme key only
  sets the CSS value; it can't load a font file, so
  `ops/librechat-overrides/index.html` gets two Google Fonts `<link>`s
  (preconnect + stylesheet, `display=swap`), re-added by
  `scripts/patch_librechat_index.sh` on every regeneration. Inter stays the
  fallback in both font-family values, so a blocked/slow font fetch never
  leaves blank text.
- **Shadows**: added `shadow2xs`/`shadowXs`/`shadowSm`/`shadowMd` (previously
  only `shadowLg` and up were set) — `shadowSm`/`shadowMd` are what the
  composer and buttons actually use, so this is what makes the always-visible
  chrome (not just dialogs/menus) read as ice-tinted instead of stock
  LibreChat's flat `#0000001a`.
- Caught mid-check: `docker compose up -d api` had silently no-op'd on the
  previous round of librechat.yaml/index.html edits — Compose only recreates a
  container when its own config (image/env/volume *list*) changes, not when a
  bind-mounted file's *contents* change, so the running process kept serving
  the old file. `docker compose restart api` is what actually reloads it; `up
  -d` only catches a changed mount list (new volume lines), not an edited file
  behind an existing one. Re-verified past "the compose command ran" this
  time: curled for the actual `fontFamily`/`shadowSm` values in the served
  `deployment-theme-boot` JSON.

## 2026-11-30: shadows, radii and glass accents via `interface.theme` + one scoped CSS patch

Extended the theme with `appearance` (deeper/softer shadows, larger
surface/menu/dialog radii — both through `interface.theme`, same mechanism as
the colors below) and backdrop-blur glass on dialogs/menus specifically
(`ops/librechat-overrides/alaska-glass.css`, loaded the same way as
`alaska-mobile.js`).

- Checked `librechat-data-provider`'s `IThemeAppearance` for a blur/
  backdrop-filter token first — there isn't one — before reaching for a CSS
  patch, so this isn't a repeat of the `customCSS` mistake below: the patch
  covers a real gap in the schema, not a guess at an unverified config key.
- Scoped to `.bg-surface-dialog`/`.bg-surface-menu` only (not the sidebar or
  composer): ui-ux-pro-max's `blur-purpose` guideline is that blur should
  signal dismissible content above the page, not decorate persistent chrome.
  Both are the same stable `bg-surface-*` utility classes Tailwind compiles
  from the theme's own color tokens, not internal/hashed ones.
  `@supports` guards the blur so an unsupported browser gets the plain solid
  `interface.theme` colors instead of a half-transparent flat tint.
- Verified past "the config loaded": curled the running container for the
  `appearance` block inside the served `deployment-theme-boot` script, and
  for the `alaska-glass.css` `<link>` and the file itself (200).

## 2026-11-30: the theme is `interface.theme`, not `interface.customCSS` (and not a file patch either)

The theme added 2026-11-29 (below) didn't show up after a restart. Cause:
`interface.customCSS` is not a config key this pinned version reads — grepping
the built image's `/app/api` and `/app/client/dist` for `customCSS` returns
nothing. The startup log's "Custom config file loaded" just echoes whatever
YAML it's given; it doesn't mean the key does anything.

First fix attempt moved the CSS into a `ops/librechat-overrides/alaska-theme.css`
file, loaded via a `<link>` patched into `index.html` — the same override
pattern as `alaska-mobile.js`. That worked, but it was still a patch: hand-set
internal `--gray-*`/`--accent-primary` CSS variables, one `.dark`/`html`
override block per mode, no schema. Reading `@librechat/api`'s
`html/theme.ts` (`createDeploymentThemeShell`, `injectDeploymentThemeBoot`)
and `librechat-data-provider`'s `themes/types.ts` (`ThemeDefinition`,
`IThemeRGB`) in the pinned image found the real mechanism: **`interface.theme`
in `librechat.yaml`** is a versioned, typed theme the server itself injects as
a `<script id="deployment-theme-boot">` block into whichever `index.html` it
reads off disk at startup (ours included — so this composes cleanly with the
existing ALASKA override, no extra patching needed). Switched to it:

- `ops/librechat-overrides/alaska-theme.css` deleted; its `<link>` removed from
  `index.html` and from `scripts/patch_librechat_index.sh`'s injection step
  (title/meta description stay patched there — there's no config key for
  those, confirmed by grep of `api/server/index.js`). The compose mount for
  the CSS file is removed from `docker-compose.override.yml`.
- `librechat.yaml` `interface.theme` now holds an inline `ThemeDefinition`
  (`version: 1`, `modes.dark`/`modes.light`, `rgb-*` keys from `IThemeRGB`) —
  the same ice-blue-on-cool-slate palette, through the supported token names
  instead of raw internals. Omitted keys fall back to LibreChat's bundled
  defaults by design (per the schema's own doc comment), so this doesn't need
  to be exhaustive.
- Verified past "the YAML loaded without error": curled the running
  container for the actual `<script id="deployment-theme-boot">` tag in the
  served page and confirmed it carries our `colors`.
- Lesson for next time editing `librechat.yaml`: a key loading without an
  error is not evidence it's a supported key in this version, and the first
  working fix isn't necessarily the right one either — worth checking the
  pinned image's own source (`node_modules/librechat-data-provider`,
  `node_modules/@librechat/api`) for a real config path before settling for a
  file-override patch. CLAUDE.md's "verify librechat.yaml keys against the
  docs" applies here too; the docs for `interface.theme` are thin (as of
  Nov 2026, mostly on LibreChat's `canary` branch), but the pinned image's own
  code is authoritative for what v0.8.9 actually does.

## 2026-11-29: ALASKA branding and a custom theme

The UI was stock LibreChat purple with the stock name. Now it's branded: the
"ice" icon, and a cool-slate dark theme over LibreChat's own CSS custom
properties (see 2026-11-30 above for where the CSS actually lives).

- `APP_TITLE=ALASKA` in `.env`/`.env.example` — browser tab, PWA home-screen
  name (via `/api/config`'s `appTitle`), and email "from" names.
- `librechat.yaml` `interface.customWelcome` changed to "What's happening?"
  (was a placeholder line).
- Theme: retints LibreChat's `--gray-*` scale to a cool slate-blue ramp and
  `--accent-primary`/`--brand-purple`/`--avatar-fill`/`--theme-welcome-backdrop`
  to ice blue, chosen with the `ui-ux-pro-max` skill (now vendored at
  `.claude/skills/ui-ux-pro-max`, copied from the owner's other repos) and
  verified against the compiled stylesheet pulled out of the running
  container. Re-verify the variable names after a LibreChat upgrade.
- Favicon/PWA icons (`favicon-16x16`, `favicon-32x32`,
  `apple-touch-icon-180x180`, `icon-192x192`, `maskable-icon`) regenerated from
  the owner's `Ice_JE4_BE6.png` and `ops/librechat-overrides/manifest.webmanifest`
  added (name/short_name/theme/background color), both bind-mounted over the
  pinned image's `/app/client/dist` — same override pattern as the existing
  `index.html`/`alaska-mobile.js` mounts (spec/TODO.md "LibreChat#4891"), and
  likewise unaffected by the hashed-bundle problem since these file names are
  stable across versions. `scripts/patch_librechat_index.sh` also now sets
  `<title>`/meta description on every regeneration, so an upgrade doesn't
  silently revert them.
- Not done: the "Contact: Miyuki" line under the ALASKA title on the welcome
  screen is computed server-side from the agent's *owner* user account's
  display name (`attachOwnerContacts`/`ownerContact.js`), not a stored agent
  field — an earlier mongosh edit to the agent's `owner_contact` field was a
  no-op (confirmed, then reverted). Changing it means renaming the account
  itself (Settings → Personalization), which is outside the narrow Mongo edit
  authorized this session.

## 2026-11-28: chat titles start with the date

Chat titles now start with the day the chat began: "2026-11-27: Trains to Edale".
LibreChat v0.8.9 can't do this itself. Its title prompt only gets `{convo}` (no
date variable), and nothing rewrites a title after it's generated.

- **Deviation from spec 7.4** (one isolated function writes Mongo): a second
  write, `LibreChatDB.prefix_titles_with_date`, sets `title` on the owner's
  `conversations` documents. It uses the same field LibreChat's own rename sets,
  leaves `updatedAt` alone (so sidebar order doesn't change) and matches the
  title it read, so a rename made at the same moment wins.
- The scheduler runs it every minute (`titles_interval`). It skips "New Chat",
  temporary chats and titles that already start with a date, and it covers
  existing chats on its first run. There's also a one-off
  `alaska-digest date-titles` command.
- The `alaskaDigest` Mongo role gains `update` on `conversations`, but no insert
  or remove. New databases get it from `mongo/init/01-create-users.js`;
  existing ones need `mongo/migrations/2026-11-28-chat-title-dates.js`, run once
  as root. Without the grant, the job logs one warning and retries every 5
  minutes; nothing else is affected.
- The nightly digest reads chat titles, so notes now show the dated titles too.

## 2026-11-28: no IAM user; backups use the owner's SSO session

The owner uses only AWS SSO (local) and GitHub OIDC (CI): no IAM users or
long-lived keys. ALASKA now follows the same pattern as TradingAgents-Funds-Runner.

- **Deviation from spec 12** ("a dedicated IAM user, this bucket only"): the
  `jyjulianwong-alaska-restic` user, its policy and access key are removed from
  `terraform/`, along with their outputs. The CI role loses its IAM permissions;
  it can manage only the backup bucket.
- `ops/backup.sh` gets short-lived credentials with
  `aws configure export-credentials` and passes them to the restic container for
  that run only. It defaults `RESTIC_REPOSITORY` to the account's bucket. It has a
  new `restore DIR` command, which `ops/restore.md` (B) now uses.
- `.env.backup` holds only `RESTIC_PASSWORD`, an optional `RESTIC_REPOSITORY`
  override and the healthcheck URL.
- Trade-off: backups need a live SSO session, so they can't run unattended. The
  old IAM user couldn't delete object versions; an SSO admin session can, so
  the protection against a compromised Mac is now the session's short lifetime
  rather than a restricted key.

## 2026-11-28: backups no longer assume a Mac-wide backup tool

The docs no longer rely on a Mac-wide file backup being turned on, since many
owners won't have one. Backups are now described as two layers: the `mongo-dump`
service's daily dumps on the Mac (database only), and restic to S3 off-site
(optional, and the only copy that survives losing the Mac).

- `ops/backup.sh` now also backs up `librechat/skill` (LibreChat skills). It
  still leaves out the live `mongo/` files (each run takes a fresh dump instead),
  the older dumps in `backups/mongo/` (restic keeps its own history) and
  `librechat/logs/`.
- `ops/restore.md` has two paths: A (database broken, from a local dump) and B
  (new Mac or lost data folder, from restic). Its table says what each backup
  covers.

## 2026-11-28: one model, `x-ai/grok-4.20`, for every role

Every model role (chat, titles, memory, summarisation, digest) now uses
`x-ai/grok-4.20`, replacing the previous per-role models. Keeping every role on
one model means private transcripts go to a single provider.

- **Deviation from spec 5.1:** the spec prefers a Gemini-family chat model, for
  video later. Grok 4.20 has no video input on OpenRouter (text, image and file
  only), so the video spike (spec 5.6) now starts at option 2 (ffmpeg frames plus
  a Whisper transcript via a `media-mcp`), unless the chat model changes first.
- **Cost:** about 10× more for the memory, summary, title and digest work than
  the previous cheap models ($1.25/$2.50 per M tokens in/out, $0.20/M for cached
  input). README "Models" has the new estimate and says how to cut it.
- README "Models", the video plan and ARCHITECTURE.md's diagrams are updated to
  match.

## 2026-11-28: temporary iOS home-screen layout patch (TODO: LibreChat#4891)

In the iOS home-screen app, LibreChat v0.8.9's composer ignores the bottom safe area:
its square bottom corners are clipped by the display and its controls sit in the
home-indicator zone. Upstream's earlier report (#4891) was locked without a fix; a
new report is drafted in `TODO.md`. LibreChat has no custom-CSS setting, so ALASKA
injects a small script into LibreChat's own page:

- `ops/librechat-overrides/alaska-mobile.js`: in standalone mode only, finds the
  composer by shape (rounded top, square bottom corners), not by its generated
  class names, and adds `env(safe-area-inset-bottom)` padding. A MutationObserver
  re-applies it when the single-page app re-mounts the composer.
- `scripts/patch_librechat_index.sh`: copies `index.html` out of the pinned image
  and adds one `<script>` tag. The output is git-ignored and version-specific (it
  references hashed bundles), so it is re-run on every LibreChat upgrade (new
  README upgrade step) and by `setup.sh`.
- `docker-compose.override.yml` mounts both into `api`. LibreChat reads
  `index.html` once at startup and still applies its own injections on top. The
  service worker doesn't cache `index.html`, and the page has no CSP today; the
  script is loaded from a separate file anyway, so a future CSP is less likely to
  block it.
- Every piece is tagged `TODO: LibreChat#4891`, so `grep -rn "TODO: LibreChat#4891"`
  finds everything to delete once upstream fixes it.
- The patch script also adds `viewport-fit=cover` to LibreChat's viewport tag.
  The first version left it out, and on the phone the padding didn't show: iOS
  reports `env(safe-area-inset-bottom)` as 0 without it. This is the same fix as
  Anon-OpenRouter-Chat's. Side effect: LibreChat's mobile `BottomBar` (the only
  place it uses the safe area itself) now gets its intended padding too.
- `viewport-fit=cover` also let the page run under the status bar, which hid
  LibreChat's header. `alaska-mobile.js` now also adds a style rule (standalone
  mode only) that pads LibreChat's root layout box
  (`#root div.flex[style*="100dvh"]`) by `env(safe-area-inset-top)`. Full-screen
  dialogs (e.g. the tools marketplace on mobile) aren't padded and may still sit
  under the status bar.
- The script writes the page in place (same inode). If a file is replaced instead,
  the running container's single-file bind mount keeps the old copy. After
  regenerating, `docker compose up -d --force-recreate api` is the safe restart.

## 2026-11-27: first run on the Mac

The first `docker compose up` worked: all seven services healthy, and LibreChat
accepted `librechat.yaml`. Two startup log lines, both LibreChat's own:

- **`[schedules] scheduler NOT started … set SCHEDULES_SINGLE_PROCESS=true`
  (error).** LibreChat v0.8.9's experimental "scheduled chats" engine won't arm
  without Redis unless told that only one LibreChat process runs. That's true
  here, so `SCHEDULES_SINGLE_PROCESS=true` is now set on the `api` service in
  `docker-compose.override.yml`. Scheduled chats stay disabled: they need
  `interface.schedules` in `librechat.yaml`, which we don't set. This is unrelated
  to ALASKA's own `scheduler` container.
- **`RAG API is either not running …` (warning), expected.** RAG is disabled on
  purpose (spec 9). LibreChat pings it unconditionally at startup
  (`packages/api/src/app/checks.ts`), so the warning stays. Effect: uploading
  documents for file search / RAG won't work. Image uploads to the vision model
  don't use RAG and are unaffected. To enable RAG later, remove `profiles:
  [disabled]` from `rag_api` and `vectordb`.
- **No 2FA (deviation from spec 5.7: "enable 2FA if the installed version supports it"),** at the owner's request. The 2FA setup step is removed from the README and TODO, and from the phone sign-in, `ARCHITECTURE.md`'s security table and the restore checklist. Access still needs a strong, unique password, closed registration, and a device on your own tailnet (LibreChat is never public). The reason the digest writes memory directly no longer cites 2FA: the REST API would mean storing your password in a script. To add 2FA later, enable it under *Settings → Account*; nothing in ALASKA depends either way.
- **README: new "Restarting after the Mac shuts down" section** (under Operations). It covers what comes back by itself after login (Tailscale with its saved serve setting, Docker Desktop restarting every container, the scheduler catching up), the three settings that depends on, what you never need to re-run, a two-command check, a symptom → fix table, clean shutdowns, and why sleep isn't a restart. Replaces two scattered one-liners, which now link to it.
- **README: new "Editing your agent's memory" section.** It covers inspecting, updating and deleting each kind of memory: daily and weekly notes (plain files, live immediately; the scheduler never revisits a digested day, but manual `daily`/`backfill` runs overwrite; `refresh-memory` rebuilds `yesterday`/`this_week` from edited notes), the inbox, the Memories panel facts, and the job-owned entries (`yesterday`, `this_week`, `now`, `space`). It also explains how to make ALASKA truly forget a day: delete the chats as well as the note, and remember the backups.
- **README: new "Updating your agent's persona" section.** The persona exists twice: `persona.md` (your master copy, also read by the services) and the agent's Instructions in LibreChat's database (what the model reads). Edits reach the model only when you paste them in again. The section gives the steps, what each part of the file affects, and the rules that keep it working. The day-to-day bullets, the setup step and the template header now link to it.
- **Added `x-ai/grok-4.20`** to the OpenRouter model list, at your request (slug checked against OpenRouter's live list: text/image/file input, tools, 2M context, $1.25/$2.50 per M tokens).
- **The default model spec now ships commented out.** It pointed at the
  placeholder `agent_REPLACE_ME`, and LibreChat doesn't skip a default spec whose
  agent is missing, as I'd assumed: every new chat failed with "Unable to load
  this chat's model or agent. Retry." Uncomment it once the ALASKA agent exists
  (README, part 3).
- **"Owner not registered yet" is now a state, not an error.** Before the owner
  registers, the scheduler logged a full traceback every 10 minutes (`now`) and put
  the digest into its 30-minute failure back-off. `LibreChatDB.owner_id` now raises
  `OwnerNotFoundError`, with a message saying to register with
  `ALASKA_OWNER_EMAIL`. The scheduler treats it as `NotReadyError`: one warning
  line, no traceback, no Healthchecks `/fail`, and the digest retries in 5 minutes.
  `alaska-digest now` exits 2 for this case. space-mcp returns a note instead of
  its sync warning. 3 new tests.

## 2026-11-27: naming rule for folders and files

Every name we control now says what kind of location it holds: folders end in
`_DIR` / `_dir`, files in `_PATH` / `_path`.

- **Env var:** `ALASKA_DATA_ROOT` → **`ALASKA_DATA_ROOT_DIR`** (default
  `~/Alaska/Data`, set by `scripts/setup.sh`). An `.env` still using the old name
  stops Compose with "set ALASKA_DATA_ROOT_DIR". `ALASKA_NOTES_DIR`,
  `ALASKA_SPACE_DIR` and `ALASKA_PERSONA_PATH` already followed the rule.
- **Shell:** `ROOT_DIR`, `ENV_PATH`, `BACKUP_ENV_PATH`, `DATA_ROOT_DIR`,
  `STAGE_DIR`, `LOCAL_STATE_PATH`, `BACKEND_PATH`; `dump_path` in the mongo-dump
  loop; `RESTORE_DIR` / `SNAPSHOT_DIR` in `ops/restore.md`. `ops/backup.sh` no
  longer falls back to the old `/data`; it stops if the data dir isn't set.
- **Python:** `INBOX_PATH`, `NotesStore._notes_dir`, `Digester._notes_dir`,
  `SpaceStore(space_dir=…)`, `tmp_path` for temporary files, plus the test helpers
  (`FIXTURE_NOTES_DIR`, `FIXTURES_DIR`, `persona_path`, `state_path`).
- **Unchanged, because other tools own them:** LibreChat's variables, restic's
  `RESTIC_REPOSITORY`, tiktoken's `TIKTOKEN_CACHE_DIR`, and Docker's `--env-file`
  / `env_file:`.

## 2026-11-27: hosted on the owner's MacBook, not a server

The owner will run ALASKA in Docker Desktop on their personal MacBook rather than
the spec's always-on Ubuntu server [2, 3, 11], and wanted the fewest admin and
device steps. They're happy to start it by hand after a restart, as long as the
data persists and day-to-day use is convenient.

- **Sleep is the trade-off.** ALASKA is reachable from the phone only while the Mac
  is awake, logged in and online. The README says so up front and explains how to
  stay awake on power (*Prevent automatic sleeping…*, or `caffeinate -s`).
- **No host scheduling.** `ops/crontab` and `ops/alaska.service` are gone: cron on a
  sleeping laptop just skips jobs, and systemd isn't on macOS. A new long-running
  **`scheduler`** service (`alaska-digest schedule`, `digest/scheduler.py`)
  refreshes `now` every 10 minutes, and within a minute of waking. It runs the
  nightly digest once local time passes 03:00 (`ALASKA_DIGEST_AFTER_HOUR`) and
  **catches up** every day missed while the Mac slept, up to 7 back. Progress is
  saved per day in `notes/.schedule-state.json`, and failures are retried after 30
  minutes rather than every tick. Covered by 10 new tests with a fake clock. The
  one-shot `digest` service remains for manual runs.
- **Starting after a reboot needs no commands.** Every service is
  `restart: unless-stopped`, Docker Desktop starts at login by default, and
  `tailscale serve` settings persist. If something doesn't come back,
  `docker compose up -d` does it.
- **Data lives in `~/Alaska/Data`** (`ALASKA_DATA_ROOT_DIR`) instead of `/data`. It's
  outside the repo, and outside Desktop/Documents, which iCloud Drive may sync and
  which would corrupt a live database. `scripts/setup.sh` warns if the path looks
  synced. There's no more `/data` default: Compose refuses to start until
  `ALASKA_DATA_ROOT_DIR` is set.
- **Backups are Time Machine by default.** A new **`mongo-dump`** service writes
  a compressed `mongodump` into `~/Alaska/Data/backups/mongo` on start and every 24
  hours of awake time, keeping 14. So Time Machine always has a consistent copy of
  the database, not just live WiredTiger files. restic → S3 (`ops/backup.sh`,
  Terraform, `scripts/bootstrap.sh`) is now an optional off-site layer, run by
  hand. `backup.sh` no longer uses GNU-only `date -I`. `ops/restore.md` is
  rewritten around three cases: database only from a dump; new Mac or lost folder
  from Time Machine; off-site from restic. *Unverified:* that the
  `mongo:8.0.20` image ships `mongodump`/`mongorestore`. It has for years, but
  check the first dump appears.
- **One setup command.** `scripts/setup.sh` creates `persona.md` from the template,
  generates every secret, fills `UID` / `GID` (`id -u` / `id -g`) and
  `ALASKA_DATA_ROOT_DIR`, and creates the data folders. It's safe to re-run and never
  overwrites anything.
- **Simpler Tailscale.** The Mac is your own device, so there's no tag, no ACL
  step, no `ufw`, and no SSH. `tailscale serve --bg 3080` is run from the Mac's
  Tailscale app CLI. `ops/tailscale-acl.hujson` is now an optional
  `autogroup:self` policy, for tailnets shared with other people. Disabling the
  Mac's key expiry is optional.
- **Healthchecks is optional.** On a laptop, "didn't run" usually just means
  "asleep". `ops/healthchecks.md` now recommends only the digest check, with a
  2-day grace.
- **No change to:** LibreChat config, the MCP servers, memory, the persona split,
  Mongo users, network isolation, or `127.0.0.1:3080` as the only published port.
- The README's separate host setup and staged setup sections are replaced by a
  single "Setup on your Mac" with five parts. Each part keeps its acceptance checks.

## 2026-11-27: private persona, public template

At the owner's request, the persona no longer goes in git, so the repo is safe to
make public.

- **`persona/persona-template.md`** is committed and public-safe. It's the same
  prompt as before, with working examples (London, an attic flat), so a fresh
  setup runs end to end. Its header explains how to use it.
- **`persona/persona.md`** is now git-ignored. It's your private copy, created
  with `cp persona/persona-template.md persona/persona.md`, and it's the file the
  services read (mounted read-only into context-mcp, space-mcp and digest) and
  that you paste into the agent. The host's copy is the real one: `git pull` never
  touches it, and `ops/backup.sh` already backs up `persona/`, so restic is its
  only copy off the host. `ops/restore.md` now restores it from the backup rather
  than from git.
- Template improvements reach your copy by hand
  (`diff persona/persona-template.md persona/persona.md`); nothing merges
  automatically.
- Tests check the template always, and your `persona.md` when it exists, for a
  parsable `Home:` line and a parsable default space. A fresh clone or CI (no
  `persona.md`) still passes.
- If `persona.md` is missing on the host, space-mcp exits at start with a message
  saying how to create it. Because LibreChat waits for space-mcp to be healthy,
  the stack won't come up half-configured. The `now` refresher and the
  time/weather tools give the same hint.

## 2026-11-27: spatial context (the assistant's space)

Not in the spec; added at the owner's request. ALASKA now lives somewhere, like a
person: a space with any number of attributes, set as a default in the persona,
which the owner can change mid-chat. ALASKA knows the current state in every chat,
and updates its own state as it acts.

- **The default is in the persona.** A ```yaml block under a new "# Your space"
  section holds any attributes, nested any way. The model reads it as part of its
  instructions, and space-mcp parses the same text. A placeholder default (a
  cluttered attic flat) is there for you to replace.
- **New `space-mcp` server** (`src/alaska/space_mcp/`, library `src/alaska/space/`)
  with four tools: `get_space`, `update_space(set, remove, reason, by)`,
  `reset_space(reason)` and `space_history(n)`.
  - Changes are `"path = value"` strings plus paths to remove, so any attribute can
    be added at any depth. The tool schema is deliberately flat (arrays of strings
    plus two strings); nested-object and union schemas aren't handled reliably by
    every provider.
  - Every change records who made it: `owner`, or `assistant` (small, plausible
    changes to its own state, e.g. "made tea"). The persona makes owner changes
    authoritative, even when absurd.
- **State persists across chats, like a home.** It's stored in
  `/data/space/state.json`, with an append-only `history.jsonl`, and backed up.
  A lamp switched off stays off until changed or reset. Editing the persona's
  default re-baselines the live space to the new default, detected by
  fingerprint and logged.
- **It's in context by default.** On every change, space-mcp rewrites the `space`
  memory entry straight away, so the next message and every new chat see the
  current space without a tool call. This uses the same dynamic-tail mechanism as
  `now`, so the persona's prompt cache is untouched. `get_space` also re-syncs the
  entry, which self-heals it if it's edited or deleted in the UI.
- **The size is bounded.** A change that would push the rendered space past
  `ALASKA_SPACE_MAX_CHARS` (2,000 characters, about 500 tokens) is refused, with a
  message asking the model to drop stale attributes in the same call. Because of
  this, **memory `tokenLimit` is raised from 2,000 to 2,500** (spec 5.3 targets
  ≤ 2,000) and `charLimit` from 1,200 to 2,000. Job-owned keys take at most
  about 1,100 tokens (`yesterday` + `this_week` + `now` + `space`), leaving about
  1,400 for facts about you.
- **Least privilege.** space-mcp is on the internal network only, with no
  internet. A new Mongo user `alaska_space` can only read `users` and
  insert/update `memoryentries`. The persona is mounted read-only; `/data/space`
  is read-write. If `ALASKA_OWNER_EMAIL` isn't set yet, space-mcp still starts
  (LibreChat waits for it to be healthy) and just skips the memory sync. Setting
  the email moved to the first setup step in the README for that reason.
  **Existing Mongo data directories** don't re-run the init script. Create the
  user by hand with the `createRole`/`createUser` lines for `alaskaSpace` from
  `mongo/init/01-create-users.js`, run as root in mongosh. Not needed on a fresh
  install.
- **YAML 1.2 booleans.** The default space is parsed so that `radio: off` or
  `lights: on` stay words. Plain YAML 1.1 would turn them into `false`/`true`.
- `src/alaska/digest/librechat_db.py` moved to `src/alaska/librechat/db.py`, since
  both the digest and space-mcp now write memory through it.
- Tests: 25 new, covering default parsing (including a guard on the real
  persona), changes, rendering, persistence, re-baselining, the size budget, and
  the MCP tools end to end with a memory-sync failure. 110 tests in total.

## 2026-11-27: time and weather in context by default

The tools alone didn't meet the requirement: the model only saw the time and weather
when it chose to call a tool, and models skip tool calls on casual messages.

- **New `now` memory entry**, refreshed every 10 minutes by
  `alaska-digest now` (`ops/crontab`). It holds the local date, time, UTC offset,
  part of day, and a compact weather summary (now, today, tomorrow, rain in the
  next 3 hours) for the home location, in about 115 tokens. LibreChat v0.8.9 loads
  memory from Mongo on every request and injects it into the *dynamic tail* of the
  system prompt, after the cached persona (`client.js` → `formatMemoryContext` →
  `additional_instructions`). So this reaches every chat with no tool call, and
  the persona's prompt cache is untouched. No LLM is involved: it's geocode,
  forecast, format, then one memory upsert via the existing
  `LibreChatDB.set_memory`, under the digest's existing least-privilege Mongo user.
- **Rejected: LibreChat's `{{current_datetime}}` prompt variable** in the persona.
  It's exact to the second, but (a) if instructions contain any time variable,
  LibreChat moves the *whole* persona out of the cache-marked prefix
  (`agents/initialize.ts`), (b) it uses the browser's timezone rather than the
  home location, and (c) it gives no weather. The trade-off of the `now` entry is
  a clock up to 10 minutes old. The persona tells the model to call
  `get_local_time` when the exact minute matters.
- **The home location is read from the persona file.** `context/home.py` parses
  the `Home:` line of `persona/persona.md`, which is mounted read-only into the
  digest and context-mcp containers. The model reads the same line in its
  instructions, so there's one place to set it. `ALASKA_HOME_LOCATION` is now an
  override (e.g. while travelling) rather than a second source. Tool calls
  without a location mean home.
- `geo`, `clock` and `weather` moved from `context_mcp/` into a shared `context/`
  library (httpx only), used by both the MCP server and the refresher.
- `now` is added to `memory.validKeys`, and the memory agent is told never to
  write it. Total job-owned memory is now about 600 tokens of the 2,000-token
  limit.
- **Optional Healthchecks check `alaska-now`** (`ALASKA_HC_NOW_PING_URL`). A dead
  refresher leaves a stale clock in every chat that the model can't detect.
- If memory is switched off in a chat, there's no `now` entry; the persona then
  falls back to calling `get_local_time`.
- Tests: persona `Home:` parsing (including a guard on the real persona file),
  the compact formatter and its token size, refresh with a weather outage, and
  the CLI writing the memory entry. 85 tests in total. The `now` value was also
  generated once against the live Open-Meteo API, with home read from the real
  persona.

## 2026-11-27: time and location awareness

Not in the spec; added at the owner's request.

- **New `context-mcp` server** (`src/alaska/context_mcp/`,
  `docker/context-mcp.Dockerfile`) with two tools:
  - `get_local_time(location)`: date, time, timezone abbreviation and UTC offset,
    ISO week and part of day. It's computed locally with `zoneinfo` from the
    place's IANA timezone, so it's correct across DST and in any zone.
  - `get_weather(location, days=1..7)`: current conditions, the next 6 hours, and
    a daily forecast (min/max, conditions, chance and amount of rain, sunrise and
    sunset, UV when it matters).
  Data comes from [Open-Meteo](https://open-meteo.com), which is free, needs no
  API key or account, and is meant for non-commercial use (this is personal use).
  Place names are geocoded by Open-Meteo too; "City, Country" picks the right
  Manchester. Results are cached: places for the life of the process, forecasts
  for 10 minutes.
- **The location is set in the persona** ("Where you are" → *Home*), as asked. The
  model passes it to the tools. `ALASKA_HOME_LOCATION` is an optional fallback for
  calls without a location. Units: `ALASKA_TEMPERATURE_UNIT` (default celsius) and
  `ALASKA_WIND_SPEED_UNIT` (default mph).
- **The persona tells the model it has no clock.** It must call `get_local_time`
  before anything that depends on "now", and `get_weather` for weather, clothing
  and outdoor plans. The date is deliberately *not* injected into the persona
  (e.g. via LibreChat's `{{current_datetime}}` prompt variable): the persona is the
  first thing in every prompt, and a value that changes every message would
  defeat prompt caching (spec 5.2).
- **A separate server, not more tools on notes-mcp.** Weather needs the internet,
  while notes-mcp holds private data on a network with no route out. context-mcp
  is on the internal and egress networks, holds no data, mounts only the persona
  (read-only; see the next entry), and runs
  read-only, non-root and without capabilities. LibreChat's SSRF exemption list
  gains exactly `context-mcp:8001`.
- `common/mcp_app.py` now builds both MCP servers (stateless streamable HTTP,
  `/health`, DNS-rebinding protection off for Docker service names).
- Tests: geocoding disambiguation, caching and errors, DST and cross-midnight time
  formatting, and forecast formatting against real Open-Meteo responses recorded
  on 2026-11-27. An end-to-end MCP client test now covers both servers. 73 tests in
  total. The tools were also checked once against the live Open-Meteo API.

## 2026-11-27: initial build

First build against [`docs/SPEC-V1.md`](docs/SPEC-V1.md), on LibreChat **v0.8.9**
(config `1.3.19`). Every deliberate deviation from the spec is listed below, with
the reason. Spec section numbers are in brackets.

### Deviations from the spec

#### Repository and conventions

- **One Python package instead of per-service projects** [4]. The spec has
  `notes-mcp/` and `digest/`, each with its own `pyproject.toml`. This repo
  follows the owner's other Python projects instead: one `src/alaska/` package,
  one root `pyproject.toml` with an extra per deployable (`notes-mcp`, `digest`),
  `docker/<name>.Dockerfile`, uv, ruff, mypy `--strict` and pytest-cov via
  pre-commit, a gitleaks scan in CI, and Terraform with an S3
  backend and an OIDC bootstrap. Shared rules such as day/week arithmetic and note
  paths live once, in `common/`. The prompts are in `src/alaska/digest/prompts/`.
- **Env var names are prefixed** [7.5]. The spec has `OPENROUTER_API_KEY`,
  `DIGEST_MODEL`, `MONGO_URI`, `NOTES_DIR` and `HC_PING_URL`. Here they are
  `ALASKA_OPENROUTER_API_KEY`, `ALASKA_DIGEST_MODEL`, `ALASKA_MONGO_URI`,
  `ALASKA_NOTES_DIR` and `ALASKA_HC_PING_URL`, matching the repo convention of a
  prefix in pydantic-settings. The prefix is also needed: LibreChat loads `.env`
  wholesale, and a bare `OPENROUTER_API_KEY` reroutes its built-in OpenAI
  endpoint to OpenRouter. LibreChat's own key is `OPENROUTER_KEY`, as its docs
  require. The digest uses a **separate** OpenRouter key so it has its own spend
  limit.
- **The spec is kept in the repo** as `docs/SPEC-V1.md`, so this changelog has
  something to point at.
- **Terraform for the backup bucket** (not in the spec). The S3 bucket, its
  lifecycle and policy, and the restic IAM user are code (`terraform/`), deployed
  by `deploy-terraform.yml`, like the owner's other AWS resources. Nothing else
  is deployed by CI: the host has no inbound access and pulls `main` itself.

#### Docker Compose [9]

- **`docker-compose.yml` is upstream's file, verbatim, including its unpinned
  `:latest` images.** All pins and changes are in the override. Upstream's `api`
  image (`registry.librechat.ai/librechat-ai/librechat-dev:latest`) is replaced
  with the release image `ghcr.io/librechat-ai/librechat:v0.8.9`. The project
  moved from `danny-avila` to `LibreChat-AI`, and the old GHCR repository stops at
  v0.8.8-rc4. Because the base file is untouched, an upgrade is just "replace the
  file".
- **Unused upstream services are disabled, not deleted.** `admin-panel`,
  `meilisearch`, `vectordb` and `rag_api` get `profiles: [disabled]`, so they never
  start and the base stays verbatim.
- **`!override` tags** replace upstream's all-interfaces `${PORT}:${PORT}` binding
  and its `depends_on: rag_api`. This needs Docker Compose ≥ 2.24.4.
- **Two networks.** `internal` (`internal: true`) holds Mongo and notes-mcp, with no
  route out. `api` and `digest` are also on `egress`. This goes beyond the spec's
  "Mongo not published".
- **The digest is a Compose service** (`profiles: [jobs]`, `docker compose run`)
  rather than a host Python install. That keeps it pinned and isolated, and lets
  it reach Mongo by service name.

#### LibreChat configuration [5]

- **Summarisation** [5.4] exists in v0.8.9 as a top-level `summarization` block;
  the old per-endpoint `summarize` / `summaryModel` keys have been removed. Its
  trigger is a ratio of the agent's context budget, with no absolute token
  option, and the chat model has a 1M window, where 60% would be 600k. So the
  agent caps its own budget at **`maxContextTokens = 75000`**, and
  `trigger: token_ratio 0.6` fires at about 45k, inside the spec's 40–50k.
  `retainRecent.turns: 20` is LibreChat's maximum, at the top of the spec's
  15–20 range. Both prompts (`prompt`, `updatePrompt`) are custom, to keep
  decisions, commitments, open loops and facts.
- **Web search uses LibreChat's tool, not OpenRouter's `:online`** [5.5]. The
  spec's initial choice has two problems. `:online` searches on *every* request,
  adding cost and latency to "morning" as much as to "latest on X". It applies to
  a model, not an agent, so a separate "search preset" would lose the persona,
  memory and notes tools. LibreChat's own `webSearch` is a tool the agent calls
  only when needed, and it renders its sources in the UI. It uses
  **Keenable** for search and scraping, which needs no key, with no reranker, so
  it adds no new infrastructure. Serper is documented as the switch if quality
  disappoints.
- **Docker-internal MCP needs an SSRF exemption** [8]. LibreChat blocks private
  addresses for MCP by default, so `mcpSettings.allowedAddresses:
  ["notes-mcp:8000"]` exempts exactly that service and port.
- **The memory agent has custom instructions** [5.3]. They replace LibreChat's
  default "only when asked" behaviour with the spec's "record durable facts",
  forbid writing `yesterday`/`this_week`, and forbid sensitive identifiers.
  `memory.agent.enabled: true` is required in v0.8.9. A per-key `charLimit: 1200`
  is added on top of the 2,000-token total.
- **The default agent is referenced by id** [5.2]. Agents live in Mongo, not
  YAML, so `modelSpecs` carries a placeholder `agent_id` that you replace after
  creating the agent (README setup). LibreChat filters out a spec whose agent
  doesn't exist, so the placeholder is harmless.

#### Digest job [7]

- **The Mongo user is not purely read-only** [7.1, 9]. Writing memory (7.4) needs
  writes, so `alaska_digest` has a custom role: `find` on the whole LibreChat
  database, and `insert`/`update` on `memoryentries` only. There is no `remove`
  and no access to anything else.
- **Memory is written directly to Mongo** [7.4]. LibreChat does have a memory REST
  API, but it requires an interactive JWT session, which doesn't work with 2FA for
  a headless job. The write mirrors LibreChat's own `setMemory` exactly: upsert on
  `{userId, key, agentId: null}`, `tokenCount` via tiktoken `o200k_base`, and
  `updated_at`. It lives in one function, `LibreChatDB.set_memory`, with a comment
  block and a schema test. The spec's fallback (the persona calls
  `get_day`/`get_week` when the keys are missing) is in the persona too.
- **Memory values carry their dates**, e.g. `Thu 26 Nov 2026: …` and
  `Week 2026-W48 (Mon 23 Nov–Thu 26 Nov 2026): …`. If the job stops running, the
  model can see the memory is stale instead of presenting old news as yesterday.
  A day without chats sets `yesterday` to "no chats that day" rather than leaving
  the previous day in place.
- **One cron entry, not a separate weekly rollup line** [3, 7.3]. `run` digests
  yesterday and, if yesterday was Sunday, rolls up that ISO week straight after.
  That's the spec's "Sunday night, after the daily digest", in the same process,
  so the rollup can never run before its last daily. `weekly --week` remains for
  manual runs.
- **`this_week` on Mondays** [7.4]: it covers the ISO week containing the
  digested day, so on Monday morning it describes the week just ended (labelled
  with its dates) rather than an empty new week.
- **Temporary chats are excluded** from digests. You opted out of keeping them.
- **Front matter is written by the job, not the model** [7.2]. The model writes
  only the sections, and any front matter it adds itself is stripped. This keeps
  `date`, `type` and `conversations` exact.
- **Extra CLI commands**: `daily`, `weekly`, `refresh-memory` and `backfill`,
  alongside the nightly `run`. Only `run` pings Healthchecks.
- **Cost logging** [7.5, 13] is per run (tokens and cost from OpenRouter's usage
  accounting) plus month-to-date spend for the digest's key (`GET /key`). The
  chat key's spend is visible in OpenRouter's dashboard; this job can't read
  another key's usage.

#### Notes MCP server [8]

- **A fifth tool, `get_inbox`**, so you can review candidate facts from the phone
  ("anything in the inbox?") instead of over SSH.
- **Search is in Python**, not a ripgrep subprocess: same case-insensitive
  substring behaviour, and no extra binary in a read-only container.
- **Stateless streamable HTTP, with DNS-rebinding protection off.** The MCP SDK's
  protection only allows `localhost` Host headers, which would reject LibreChat's
  `notes-mcp:8000`. The server is only reachable on the internal network, and a
  test asserts that the service-name Host header is accepted.
- The output cap is enforced as **8,000 characters** (≈2,000 tokens).

#### Backups [12]

- **The restic IAM user has Get/Put/Delete/List, not just Put and List.** restic
  reads its own config, index and locks, and deletes lock files and pruned packs;
  with only PutObject and ListBucket it can't run at all. Bucket versioning plus
  no `s3:DeleteObjectVersion` means a compromised host still can't destroy
  history.
- **The 90-day lifecycle rule applies to noncurrent versions only.** Expiring live
  objects in a restic repository would delete pack files that snapshots still
  reference. Snapshot retention (about 90 days: 14 daily, 8 weekly, 3 monthly) is
  `restic forget --prune`, on Sundays.
- **More is backed up**: LibreChat uploads and images, and `.env.backup`, as well
  as the spec's list. All of it is encrypted by restic.
- **Backup credentials live in `.env.backup`**, not `.env`, because LibreChat
  loads `.env` into its own process.
- **restic runs from its pinned image** (`restic/restic:0.18.1`). The host needs
  only Docker.
- **The restore test log is in `ops/restore.md`** (linked from the README), next to
  the procedure it records.

### Not yet done or verified

- **No live stack run yet.** Docker wasn't running on the build machine, so the
  containers haven't been built or started, and LibreChat hasn't parsed
  `librechat.yaml`. Statically verified: `docker compose config` resolves the
  intended services, ports and networks; both Terraform roots pass `validate`
  and `fmt`; the shell scripts parse. The Python code passes 55 tests (93%
  coverage, including a real MCP client/server round trip over HTTP), mypy
  `--strict` and ruff.
- The README setup's acceptance checks need the real host, accounts and keys.
- The restore test isn't done yet (spec 12 requires one).
- Video spike: not started. The plan is in the README.
- The persona (now `persona/persona-template.md`, copied to your private
  `persona.md`) is a first draft for you to review (spec 6).

### Not carried over from the template repos

- **No versioning.** Market-Regime-Detector's CalVer bump (`scripts/bump_calver.py`
  and the `version_bump` CI job, which needs `GH_ADMIN_TOKEN`) was removed at the
  owner's request. `pyproject.toml` keeps a static `version = "0.1.0"` only because
  hatchling requires the field. The host tracks `main`.
