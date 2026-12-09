"""The assistant's space: parsing, changes, persistence, memory sync, MCP tools."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from alaska.common.settings import Settings
from alaska.space.default import digest_of, parse_default_space
from alaska.space.state import SpaceError, apply_changes, parse_path, render
from alaska.space.store import SpaceStore
from alaska.space_mcp.server import build_server
from tests.conftest import PERSONA_FILES, TEST_USER_EMAIL
from tests.mcp_harness import call_tools, free_port, serving

NOW = datetime(2026, 11, 27, 14, 5, tzinfo=UTC)
USER_HEADERS = {"X-Alaska-User-Email": TEST_USER_EMAIL}

PERSONA = """# Who you are
Someone.

# Your space

Default below.

```yaml
# a YAML comment, not a heading
place: lighthouse
lighting: on
objects:
  kettle: cold
  radio: off
self:
  mood: fine
```

# How you behave
"""


def _persona_path(tmp_path: Path, text: str = PERSONA) -> Path:
    path = tmp_path / "persona.md"
    path.write_text(text)
    return path


def _store(tmp_path: Path, persona_path: Path, max_chars: int = 2000) -> SpaceStore:
    return SpaceStore(
        tmp_path / "space",
        lambda: parse_default_space(persona_path.read_text()),
        tz_name="Europe/London",
        max_chars=max_chars,
        now=lambda: NOW,
    )


# ---------------------------------------------------------------- default


def test_parse_default_keeps_on_off_as_words() -> None:
    space = parse_default_space(PERSONA)
    assert space == {
        "place": "lighthouse",
        "lighting": "on",
        "objects": {"kettle": "cold", "radio": "off"},
        "self": {"mood": "fine"},
    }


@pytest.mark.parametrize("persona_path", PERSONA_FILES)
def test_persona_default_space_parses(persona_path: Path) -> None:
    # space-mcp refuses to start if this breaks.
    assert parse_default_space(persona_path.read_text())


def test_template_default_space_keeps_on_off_words() -> None:
    template = PERSONA_FILES[0].values[0]
    assert isinstance(template, Path) and template.name == "persona-template.md"
    assert parse_default_space(template.read_text())["objects"]["radio"] == "off"


@pytest.mark.parametrize(
    "text",
    [
        "# Who\nno space section",
        "# Your space\nno block\n# Next\n```yaml\na: 1\n```",
        "# Your space\n```yaml\n- just\n- a list\n```",
        "# Your space\n```yaml\na: [unclosed\n```",
    ],
)
def test_parse_default_errors(text: str) -> None:
    with pytest.raises(SpaceError):
        parse_default_space(text)


def test_digest_ignores_key_order() -> None:
    assert digest_of({"a": 1, "b": {"c": 2}}) == digest_of({"b": {"c": 2}, "a": 1})
    assert digest_of({"a": 1}) != digest_of({"a": 2})


# ----------------------------------------------------------------- changes


def test_apply_changes_set_nested_new_and_replace() -> None:
    base = parse_default_space(PERSONA)
    result = apply_changes(
        base,
        ["lighting = off, pitch dark", "pets.cat.name = Biscuit", "objects.kettle.state = boiling"],
        [],
    )
    assert result.space["lighting"] == "off, pitch dark"
    assert result.space["pets"] == {"cat": {"name": "Biscuit"}}
    # A plain value becomes a group when a sub-attribute is set.
    assert result.space["objects"]["kettle"] == {"state": "boiling"}
    assert base["lighting"] == "on"  # input untouched


def test_apply_changes_remove_and_prune() -> None:
    base = {"objects": {"radio": "off"}, "place": "x"}
    result = apply_changes(base, [], ["objects.radio", "ghost", "place.inner"])
    assert result.space == {"place": "x"}  # empty `objects` group pruned
    assert result.removed == ["objects.radio"]
    assert result.not_found == ["ghost", "place.inner"]


@pytest.mark.parametrize(
    "bad", ["no equals sign", "= value", "a..b = x", "a = ", ".a = x", "a.b.c.d.e.f.g = x"]
)
def test_apply_changes_rejects_bad_assignments(bad: str) -> None:
    with pytest.raises(SpaceError):
        apply_changes({}, [bad], [])


def test_parse_path_trims() -> None:
    assert parse_path(" self . mood ") == ["self", "mood"]


def test_render() -> None:
    text = render({"a": "x  y", "g": {"b": True, "c": None, "d": [1, "two"]}, "e": {}})
    assert text == "a: x y\ng:\n  b: yes\n  c: none\n  d: 1, two\ne:"


# ------------------------------------------------------------------- store


def test_store_initialises_persists_and_logs(tmp_path: Path) -> None:
    persona_path = _persona_path(tmp_path)
    store = _store(tmp_path, persona_path)
    assert store.current().last_reason == "persona default"

    snap = store.update(["lighting = off"], ["objects.radio"], "owner switched it off", "owner")
    again = _store(tmp_path, persona_path).current()  # fresh instance reads the file
    assert again.space == snap.space and again.space["lighting"] == "off"
    assert "radio" not in again.space["objects"]

    history = store.history()
    assert [h["by"] for h in history] == ["system", "owner"]
    assert history[-1]["set"] == {"lighting": "off"}
    assert history[-1]["removed"] == ["objects.radio"]
    state = json.loads((tmp_path / "space" / "state.json").read_text())
    assert state["last_by"] == "owner" and state["version"] == 1


def test_store_memory_value(tmp_path: Path) -> None:
    store = _store(tmp_path, _persona_path(tmp_path))
    snap = store.update(["self.mood = cross"], [], "kettle broke", "assistant")
    value = store.memory_value(snap)
    assert value.startswith(
        "Your space right now (last change Fri 27 Nov 14:05 by assistant: kettle broke):\n```yaml\n"
    )
    assert value.endswith("```")
    assert "  mood: cross" in value


def test_store_rejects_bad_updates(tmp_path: Path) -> None:
    store = _store(tmp_path, _persona_path(tmp_path))
    with pytest.raises(SpaceError, match="`by`"):
        store.update(["a = b"], [], "x", "someone")
    with pytest.raises(SpaceError, match="reason"):
        store.update(["a = b"], [], "  ", "owner")
    with pytest.raises(SpaceError, match="nothing to change"):
        store.update([], [], "x", "owner")
    with pytest.raises(SpaceError, match="none of these exist"):
        store.update([], ["ghost"], "x", "owner")


def test_store_enforces_size_budget(tmp_path: Path) -> None:
    store = _store(tmp_path, _persona_path(tmp_path), max_chars=300)
    with pytest.raises(SpaceError, match="limit 300"):
        store.update(
            [f"clutter.item{i} = a very ordinary object" for i in range(20)], [], "x", "owner"
        )
    assert "clutter" not in store.current().space  # nothing half-applied


def test_store_rebaselines_when_persona_default_changes(tmp_path: Path) -> None:
    persona_path = _persona_path(tmp_path)
    store = _store(tmp_path, persona_path)
    store.update(["lighting = off"], [], "owner", "owner")
    persona_path.write_text(PERSONA.replace("place: lighthouse", "place: houseboat"))
    snap = store.current()
    assert snap.space["place"] == "houseboat" and snap.space["lighting"] == "on"
    assert snap.last_reason == "persona default changed"
    assert store.history()[-1]["reason"] == "initialised from persona default changed"


def test_store_reset(tmp_path: Path) -> None:
    store = _store(tmp_path, _persona_path(tmp_path))
    store.update(["lighting = off"], [], "owner", "owner")
    snap = store.reset("fresh start")
    assert snap.space["lighting"] == "on"
    assert store.memory_value(snap).startswith(
        "Your space right now (reset to default: fresh start, Fri 27 Nov 14:05):"
    )


# --------------------------------------------------------------- MCP server


class FakeMemory:
    def __init__(self, fail: bool = False) -> None:
        self.values: list[tuple[str, str]] = []
        self.fail = fail

    def write(self, value: str, user_email: str) -> None:
        if self.fail:
            raise ConnectionError("mongo down")
        self.values.append((value, user_email))


def _settings(tmp_path: Path, port: int) -> Settings:
    persona_dir = tmp_path / "persona"
    persona_dir.mkdir(exist_ok=True)
    _persona_path(persona_dir, text=PERSONA).rename(persona_dir / f"{TEST_USER_EMAIL}.md")
    return Settings(
        space_mcp_host="127.0.0.1",
        space_mcp_port=port,
        space_dir=tmp_path / "space",
        persona_dir=persona_dir,
        timezone="Europe/London",
    )


def test_space_server_tools_sync_memory(tmp_path: Path) -> None:
    port = free_port()
    memory = FakeMemory()
    mcp, _, _ = build_server(_settings(tmp_path, port), memory, now=lambda: NOW)
    with serving(mcp, port) as url:
        tools, (updated, bad, current, history, reset) = call_tools(
            url,
            [
                (
                    "update_space",
                    {
                        "set": ["lighting = off", "pets.cat = Biscuit, asleep on the radiator"],
                        "remove": ["objects.radio"],
                        "reason": "owner switched the lamp off and brought a cat",
                        "by": "owner",
                    },
                ),
                ("update_space", {"set": ["oops"], "reason": "x", "by": "owner"}),
                ("get_space", {}),
                ("space_history", {"n": 5}),
                ("reset_space", {"reason": "owner asked"}),
            ],
            headers=USER_HEADERS,
        )
    assert tools == {"get_space", "update_space", "reset_space", "space_history"}
    assert updated.startswith("Updated.\n\nYour space right now (last change")
    assert "cat: Biscuit, asleep on the radiator" in updated
    assert bad.startswith("error: expected 'path = value'")
    assert "Recent changes:" in current and "lighting: off" in current
    assert "owner: owner switched the lamp off and brought a cat (lighting = off;" in history
    assert reset.startswith("Reset to default.")
    # Memory was written on every change (and on get_space), latest = reset default.
    assert len(memory.values) == 3
    assert "lighting: on" in memory.values[-1][0]
    assert all(email == TEST_USER_EMAIL for _, email in memory.values)


def test_space_server_reports_memory_sync_failure(tmp_path: Path) -> None:
    port = free_port()
    settings = _settings(tmp_path, port)
    mcp, store_for, _ = build_server(settings, FakeMemory(fail=True), now=lambda: NOW)
    with serving(mcp, port) as url:
        _, (text,) = call_tools(
            url,
            [("update_space", {"set": ["a = b"], "reason": "x", "by": "owner"})],
            headers=USER_HEADERS,
        )
    assert "warning: saved, but the memory entry couldn't be updated" in text
    assert store_for(TEST_USER_EMAIL).current().space["a"] == "b"  # the change itself still landed


class UnregisteredMemory:
    def write(self, value: str, user_email: str) -> None:
        from alaska.librechat.db import UserNotFoundError

        raise UserNotFoundError("no LibreChat account yet")


def test_space_server_before_registration_is_a_note_not_a_warning(tmp_path: Path) -> None:
    port = free_port()
    settings = _settings(tmp_path, port)
    mcp, store_for, _ = build_server(settings, UnregisteredMemory(), now=lambda: NOW)
    with serving(mcp, port) as url:
        _, (text,) = call_tools(
            url,
            [("update_space", {"set": ["a = b"], "reason": "x", "by": "owner"})],
            headers=USER_HEADERS,
        )
    assert "note: saved; it reaches memory once your account exists" in text
    assert store_for(TEST_USER_EMAIL).current().space["a"] == "b"


def test_space_server_fails_closed_without_header(tmp_path: Path) -> None:
    port = free_port()
    mcp, _, _ = build_server(_settings(tmp_path, port), FakeMemory(), now=lambda: NOW)
    with serving(mcp, port) as url:
        _, (text,) = call_tools(url, [("get_space", {})])  # no headers at all
    assert text.startswith("error:") and "X-Alaska-User-Email" in text


def test_space_server_two_users_are_isolated(tmp_path: Path) -> None:
    port = free_port()
    settings = _settings(tmp_path, port)
    other_email = "other@example.com"
    _persona_path(settings.persona_dir, text=PERSONA.replace("lighthouse", "houseboat")).rename(
        settings.persona_dir / f"{other_email}.md"
    )
    memory = FakeMemory()
    mcp, _, _ = build_server(settings, memory, now=lambda: NOW)
    with serving(mcp, port) as url:
        _, (mine,) = call_tools(
            url,
            [("update_space", {"set": ["lighting = off"], "reason": "x", "by": "owner"})],
            headers=USER_HEADERS,
        )
        _, (theirs,) = call_tools(
            url, [("get_space", {})], headers={"X-Alaska-User-Email": other_email}
        )
    assert "lighting: off" in mine
    assert "place: houseboat" in theirs and "lighting: off" not in theirs
