#!/usr/bin/env bash
# TODO: LibreChat#4891 workaround. Remove this script once LibreChat pads its
# composer for the iOS bottom safe area itself (see TODO.md → "Reporting it
# upstream"). Everything belonging to this workaround is tagged
# "TODO: LibreChat#4891": grep for it to remove it all.
#
# Writes ops/librechat-overrides/index.html: LibreChat's own index.html, copied
# out of the pinned image, plus one <script> tag that loads
# ops/librechat-overrides/alaska-mobile.js. docker-compose.override.yml mounts
# both into the api container.
#
# The built page references hashed bundles (assets/index.<hash>.js), so it is
# specific to one LibreChat version: RE-RUN THIS AFTER EVERY LIBRECHAT UPGRADE,
# then `docker compose up -d api`. scripts/setup.sh runs it too. Safe to re-run.
#
# Usage: scripts/patch_librechat_index.sh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"
OUT_DIR="ops/librechat-overrides"
OUT_PATH="$OUT_DIR/index.html"
TMP_PATH="$OUT_PATH.tmp"
MARKER="alaska-mobile.js"

die() { echo "patch_librechat_index: error: $*" >&2; exit 1; }

command -v jq >/dev/null || die "jq is not installed (brew install jq)"
IMAGE="$(docker compose config --format json | jq -r '.services.api.image')"
[[ -n $IMAGE && $IMAGE != null ]] || die "couldn't read the api image from docker compose config"

mkdir -p "$OUT_DIR"
docker run --rm --entrypoint cat "$IMAGE" /app/client/dist/index.html >"$TMP_PATH" \
  || die "couldn't read /app/client/dist/index.html from $IMAGE"
grep -q '</head>' "$TMP_PATH" || die "no </head> in $IMAGE's index.html; LibreChat's page changed"
grep -q "$MARKER" "$TMP_PATH" && die "$IMAGE's index.html already loads $MARKER"

# Three edits, all written to $OUT_PATH in place (`>` keeps its inode; an editor's
# rename-over would leave the running container's single-file bind mount on the old
# copy):
#   1. The <script> tag before </head>. It carries its own TODO comment, so it's
#      findable in the page too.
#   2. TODO: LibreChat#4891 workaround. viewport-fit=cover on LibreChat's viewport
#      <meta>. Without it iOS reports env(safe-area-inset-bottom) as 0, so the
#      padding in alaska-mobile.js does nothing. Same fix as Anon-OpenRouter-Chat
#      (commit 03394a9). The tag spans several lines, hence perl -0777, not sed.
#   3. ALASKA branding: <title> and the meta description. The React app sets
#      document.title from APP_TITLE once it hydrates, but this is what shows in
#      the tab/PWA splash before that, and what a share link previews. There's
#      no config key for this (checked: nothing in api/server/index.js touches
#      <title>), so it has to be patched here. The theme's colors/shadows/radii
#      /font-family VALUES are NOT patched here — that's the real
#      `interface.theme` key in librechat.yaml, which the server injects into
#      whatever index.html it finds on disk at startup (ours included).
#   4. A Google Fonts <link> for Plus Jakarta Sans. `interface.theme`'s
#      fontFamily/displayFontFamily only set the CSS value; they can't load
#      the font file, so the <link> has to live here.
#   5. A <link> loading ops/librechat-overrides/alaska-glass.css: backdrop-blur
#      on dialogs/menus, the one effect `interface.theme` has no token for
#      (see that file's own header comment for why it's scoped the way it is).
sed 's#</head>#<!-- TODO: LibreChat\#4891 workaround (ALASKA). Remove once fixed upstream; see scripts/patch_librechat_index.sh. --><script src="./alaska/alaska-mobile.js" defer></script><link rel="stylesheet" href="./alaska/alaska-glass.css"></head>#' \
  "$TMP_PATH" \
  | perl -0777 -pe 's/(name="viewport"\s+content="[^"]*?)"/$1, viewport-fit=cover"/s unless /viewport-fit/' \
  | perl -0777 -pe 's#<meta\s+name="description"\s+content="[^"]*"\s*/>#<meta name="description" content="ALASKA — a personal assistant" />#s' \
  | perl -0777 -pe 's#<title>[^<]*</title>#<title>ALASKA</title><link rel="preconnect" href="https://fonts.googleapis.com" /><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin /><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:ital,wght\@0,400;0,500;0,600;0,700;0,800;1,400&display=swap" />#s' \
  >"$OUT_PATH"
rm -f "$TMP_PATH"

[[ $(grep -c "$MARKER" "$OUT_PATH") -eq 1 ]] || die "injection failed: expected exactly one $MARKER tag"
grep -q 'viewport-fit=cover' "$OUT_PATH" || die "couldn't add viewport-fit=cover to the viewport meta tag"
grep -q '<title>ALASKA</title>' "$OUT_PATH" || die "couldn't set <title>ALASKA</title>"
grep -q 'alaska-glass.css' "$OUT_PATH" || die "couldn't inject the alaska-glass.css <link> tag"
grep -q 'fonts.googleapis.com/css2?family=Plus+Jakarta+Sans' "$OUT_PATH" || die "couldn't inject the Google Fonts <link>"
echo "wrote $OUT_PATH from $IMAGE"
