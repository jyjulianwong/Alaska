"""The assistant's space: a free-form tree of attributes, and pure operations on it.

A space is any nested mapping of attribute names to values — whatever the persona's
default defines, plus whatever the owner adds later. No schema: "lighting",
"cat.name", "self.posture", "weather_inside" are all just paths.

Changes come from the model as plain strings, because a flat `list[str]` tool schema
works with every provider (nested-object and union schemas don't, reliably):

    set:    ["lighting = desk lamp off, room dark", "cat.mood = sulking"]
    remove: ["radio"]
"""

import copy
import re
from dataclasses import dataclass, field
from typing import Any

Space = dict[str, Any]

MAX_DEPTH = 6
MAX_SEGMENT = 64
_SEGMENT_RE = re.compile(r"^[^.=\n]+$")


class SpaceError(ValueError):
    """An invalid change; the message is shown to the model so it can fix the call."""


@dataclass
class ChangeResult:
    space: Space
    set: dict[str, str] = field(default_factory=dict)
    removed: list[str] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.set or self.removed)


def parse_path(path: str) -> list[str]:
    """ "cat.mood" → ["cat", "mood"]. Segments are trimmed; case is kept."""
    segments = [s.strip() for s in path.split(".")]
    if not path.strip() or any(not s for s in segments):
        raise SpaceError(f"bad path {path!r}: use dot-separated names like 'cat.mood'")
    if len(segments) > MAX_DEPTH:
        raise SpaceError(f"path {path!r} is deeper than {MAX_DEPTH} levels")
    for s in segments:
        if len(s) > MAX_SEGMENT or not _SEGMENT_RE.match(s):
            raise SpaceError(f"bad attribute name {s!r} in {path!r}")
    return segments


def parse_assignment(text: str) -> tuple[list[str], str]:
    """ "cat.mood = sulking" → (["cat", "mood"], "sulking")."""
    path, sep, value = text.partition("=")
    if not sep:
        raise SpaceError(f"expected 'path = value', got {text!r}")
    value = value.strip()
    if not value:
        raise SpaceError(f"empty value in {text!r}; to delete an attribute, use remove")
    return parse_path(path), value


def apply_changes(space: Space, set_: list[str], remove: list[str]) -> ChangeResult:
    """Returns a new space with assignments applied, then removals. Never mutates input.

    Setting a path whose parent is a plain value replaces that value with a group
    (e.g. "kettle = cold" then "kettle.state = boiling"): the owner said so.
    """
    result = ChangeResult(copy.deepcopy(space))
    for text in set_:
        segments, value = parse_assignment(text)
        node = result.space
        for segment in segments[:-1]:
            child = node.get(segment)
            if not isinstance(child, dict):
                child = {}
                node[segment] = child
            node = child
        node[segments[-1]] = value
        result.set[".".join(segments)] = value

    for path in remove:
        segments = parse_path(path)
        node = result.space
        for segment in segments[:-1]:
            child = node.get(segment)
            if not isinstance(child, dict):
                node = {}
                break
            node = child
        if segments[-1] in node:
            del node[segments[-1]]
            result.removed.append(".".join(segments))
            _prune_empty(result.space)
        else:
            result.not_found.append(".".join(segments))
    return result


def _prune_empty(node: Space) -> None:
    for key in [k for k, v in node.items() if isinstance(v, dict)]:
        _prune_empty(node[key])
        if not node[key]:
            del node[key]


def render(space: Space, indent: int = 0) -> str:
    """Compact, YAML-like text: one attribute per line, groups indented."""
    lines: list[str] = []
    pad = "  " * indent
    for key, value in space.items():
        if isinstance(value, dict):
            lines.append(f"{pad}{key}:")
            if value:
                lines.append(render(value, indent + 1))
        else:
            lines.append(f"{pad}{key}: {_scalar(value)}")
    return "\n".join(lines)


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "none"
    if isinstance(value, list):
        return ", ".join(_scalar(v) for v in value)
    return " ".join(str(value).split())
