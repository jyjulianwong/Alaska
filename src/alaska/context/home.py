"""Where the assistant lives — read from the persona, so it's set in one place.

persona/persona.md (git-ignored; created from persona/persona-template.md) has a
line under "Where you are" like

    Home: **London, United Kingdom**

The model reads it as part of its instructions; the `now` refresher and the context
MCP server read the same line from the file (mounted read-only). ALASKA_HOME_LOCATION,
if set, overrides it — useful when travelling without editing the persona.
"""

import re
from pathlib import Path

_HOME_RE = re.compile(r"^Home:\s*\**\s*(?P<place>[^*\n]+?)\s*\**\s*$", re.MULTILINE)


class HomeLocationError(ValueError):
    pass


def parse_home(persona_text: str) -> str:
    match = _HOME_RE.search(persona_text)
    if not match:
        raise HomeLocationError('persona has no "Home: City, Country" line')
    return match.group("place").strip()


def home_location(override: str, persona_path: Path) -> str:
    """ALASKA_HOME_LOCATION if set, else the persona's `Home:` line."""
    if override.strip():
        return override.strip()
    try:
        return parse_home(persona_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise HomeLocationError(
            f"can't read persona at {persona_path}: {exc}. Create it with "
            "`cp persona/persona-template.md persona/persona.md`"
        ) from exc
