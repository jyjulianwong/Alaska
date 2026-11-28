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

# Two edits, both written to $OUT_PATH in place (`>` keeps its inode; an editor's
# rename-over would leave the running container's single-file bind mount on the old
# copy):
#   1. The <script> tag before </head>. It carries its own TODO comment, so it's
#      findable in the page too.
#   2. TODO: LibreChat#4891 workaround. viewport-fit=cover on LibreChat's viewport
#      <meta>. Without it iOS reports env(safe-area-inset-bottom) as 0, so the
#      padding in alaska-mobile.js does nothing. Same fix as Anon-OpenRouter-Chat
#      (commit 03394a9). The tag spans several lines, hence perl -0777, not sed.
sed 's#</head>#<!-- TODO: LibreChat\#4891 workaround (ALASKA). Remove once fixed upstream; see scripts/patch_librechat_index.sh. --><script src="./alaska/alaska-mobile.js" defer></script></head>#' \
  "$TMP_PATH" \
  | perl -0777 -pe 's/(name="viewport"\s+content="[^"]*?)"/$1, viewport-fit=cover"/s unless /viewport-fit/' \
  >"$OUT_PATH"
rm -f "$TMP_PATH"

[[ $(grep -c "$MARKER" "$OUT_PATH") -eq 1 ]] || die "injection failed: expected exactly one $MARKER tag"
grep -q 'viewport-fit=cover' "$OUT_PATH" || die "couldn't add viewport-fit=cover to the viewport meta tag"
echo "wrote $OUT_PATH from $IMAGE"
