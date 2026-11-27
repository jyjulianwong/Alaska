"""Minimal front-matter and section handling for the digest note format.

Notes are written by this project and nothing else, so a tiny parser for the exact
shape in the README ("Note format") beats pulling in a YAML dependency.
"""

import re

_SECTION_RE = re.compile(r"^## +(.+?)\s*$", re.MULTILINE)


def render_front_matter(fields: dict[str, str | int]) -> str:
    lines = ["---", *(f"{key}: {value}" for key, value in fields.items()), "---"]
    return "\n".join(lines) + "\n"


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Returns (fields, body). Text without front matter yields ({}, text)."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text
    fields: dict[str, str] = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    body = text[end + len("\n---") :].lstrip("\n")
    return fields, body


def get_section(body: str, heading: str) -> str:
    """Returns the text under `## <heading>` up to the next `## `, stripped.

    Heading match is case-insensitive and ignores anything after the heading text
    (so "New facts" matches "## New facts about the owner").
    """
    matches = list(_SECTION_RE.finditer(body))
    for index, match in enumerate(matches):
        if match.group(1).lower().startswith(heading.lower()):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
            return body[match.end() : end].strip()
    return ""
