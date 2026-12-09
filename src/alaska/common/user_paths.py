"""Per-user directory/file paths, shared by every MCP server and the digest.

Mirrors `notes_paths.py`'s rule: a path is built only from a validated value, never
by joining a caller-supplied string onto a root. Here the validated value is an
email — the identity LibreChat forwards on every MCP call (`X-Alaska-User-Email`, set from
`{{LIBRECHAT_USER_EMAIL}}` in librechat.yaml) and the email the digest job resolves
from `LibreChatDB.all_user_emails()`. Rejecting anything that isn't a plausible email
before it touches a path is what makes one user's directory unreachable from
another's request.
"""

import re
from pathlib import Path

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.+_-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_MAX_LEN = 254  # RFC 5321


def parse_user_email(value: str) -> str:
    """Validates and lowercases an email used to key a per-user path.

    Raises ValueError on anything else — in particular, the character set allowed
    has no `/`, so this can never escape the directory it's joined onto.
    """
    candidate = value.strip().lower()
    if not candidate or len(candidate) > _MAX_LEN or not _EMAIL_RE.match(candidate):
        raise ValueError(f"expected an email address, got {value!r}")
    return candidate


def user_notes_dir(notes_root: Path, email: str) -> Path:
    return notes_root / parse_user_email(email)


def user_space_dir(space_root: Path, email: str) -> Path:
    return space_root / parse_user_email(email)


def user_persona_path(persona_dir: Path, email: str) -> Path:
    return persona_dir / f"{parse_user_email(email)}.md"
