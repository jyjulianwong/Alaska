"""The default space, read from the persona's `# Your space` section.

The persona holds the default as a fenced YAML block, so the model reads it as part
of its instructions and this module parses the very same text:

    # Your space
    ...
    ```yaml
    place: a cramped attic study above a second-hand bookshop
    lighting: one desk lamp, warm
    self:
      posture: slouched in a worn armchair
    ```
"""

import hashlib
import re
from typing import Any

import yaml

from alaska.space.state import Space, SpaceError


class _Loader(yaml.SafeLoader):
    """SafeLoader with YAML 1.2 booleans: only true/false.

    Plain YAML 1.1 turns `radio: off`, `lights: on`, `window: no` into booleans,
    which in a description of a room is never what was meant.
    """


_Loader.yaml_implicit_resolvers = {
    key: [(tag, regex) for tag, regex in resolvers if tag != "tag:yaml.org,2002:bool"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)

_SECTION_RE = re.compile(r"^#\s+Your space\s*$", re.MULTILINE)
_BLOCK_RE = re.compile(r"^```ya?ml[ \t]*\n(?P<body>.*?)^```", re.MULTILINE | re.DOTALL)


def parse_default_space(persona_text: str) -> Space:
    section = _SECTION_RE.search(persona_text)
    if not section:
        raise SpaceError('persona has no "# Your space" section')
    # The first ```yaml block after the heading, provided no other markdown heading
    # comes first (headings are checked only *before* the block: inside it, `#`
    # starts a YAML comment).
    rest = persona_text[section.end() :]
    block = _BLOCK_RE.search(rest)
    if not block or re.search(r"^#{1,6}\s", rest[: block.start()], re.MULTILINE):
        raise SpaceError('"# Your space" has no ```yaml block')
    try:
        data: Any = yaml.load(block.group("body"), Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise SpaceError(f"the default space YAML doesn't parse: {exc}") from exc
    if not isinstance(data, dict) or not data:
        raise SpaceError("the default space must be a non-empty mapping of attributes")
    return _stringify_keys(data)


def digest_of(space: Space) -> str:
    """Stable fingerprint, so an edit to the persona's default is noticed."""
    return hashlib.sha256(repr(_sorted(space)).encode()).hexdigest()[:16]


def _stringify_keys(node: dict[Any, Any]) -> Space:
    return {str(k): _stringify_keys(v) if isinstance(v, dict) else v for k, v in node.items()}


def _sorted(node: Any) -> Any:
    if isinstance(node, dict):
        return sorted((k, _sorted(v)) for k, v in node.items())
    return node
