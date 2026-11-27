import os
from pathlib import Path

import pytest

from alaska.notes_mcp.notes import NotesStore
from tests.conftest import TODAY


@pytest.fixture
def store(notes_dir: Path) -> NotesStore:
    return NotesStore(notes_dir, today=lambda: TODAY, max_chars=8000)


def test_get_day(store: NotesStore) -> None:
    assert "Peak District" in store.get_day("2026-11-23")
    assert store.get_day("2026-11-24") == "no notes for 2026-11-24"


@pytest.mark.parametrize("bad", ["../../etc/passwd", "2026-11-23.md", "yesterday", "2026/11/23"])
def test_get_day_rejects_traversal_and_bad_formats(store: NotesStore, bad: str) -> None:
    assert store.get_day(bad).startswith("error:")


def test_get_week_prefers_weekly_note(store: NotesStore) -> None:
    assert "job applications" in store.get_week("last")
    assert "job applications" in store.get_week("2026-W47")


def test_get_week_falls_back_to_dailies(store: NotesStore) -> None:
    result = store.get_week("this")
    assert result.startswith("(no weekly rollup for 2026-W48 yet")
    # Oldest first, front matter stripped.
    assert result.index("2026-11-23") < result.index("2026-11-25")
    assert "type: daily" not in result


def test_get_week_no_notes(store: NotesStore) -> None:
    assert store.get_week("2026-W10") == "no notes for 2026-W10"
    assert store.get_week("2026-W99").startswith("error:")


def test_list_recent(store: NotesStore) -> None:
    lines = store.list_recent().splitlines()
    assert lines[0].startswith("2026-11-25 (Wed): The owner debugged")
    assert lines[1].startswith("2026-11-23 (Mon): The owner planned")
    assert len(store.list_recent(1).splitlines()) == 1


def test_search_notes(store: NotesStore) -> None:
    result = store.search_notes("POTTERY")
    assert "daily/2026-11-25.md" in result
    assert "pottery class" in result.lower()
    assert store.search_notes("zebra") == "no matches for 'zebra'"
    assert store.search_notes("a").startswith("error:")


def test_search_notes_limit(store: NotesStore) -> None:
    assert len(store.search_notes("owner", limit=1).splitlines()) == 1


def test_output_capped(notes_dir: Path) -> None:
    (notes_dir / "daily" / "2026-11-20.md").write_text("x" * 50_000)
    capped = NotesStore(notes_dir, today=lambda: TODAY, max_chars=1000).get_day("2026-11-20")
    assert len(capped) == 1000
    assert capped.endswith("[truncated]")


def test_symlink_outside_notes_dir_is_refused(notes_dir: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.md"
    secret.write_text("TOP SECRET")
    os.symlink(secret, notes_dir / "daily" / "2026-11-21.md")
    store = NotesStore(notes_dir, today=lambda: TODAY)
    assert store.get_day("2026-11-21") == "no notes for 2026-11-21"
    assert "TOP SECRET" not in store.search_notes("secret")


def test_get_inbox(store: NotesStore, notes_dir: Path) -> None:
    assert "Prefers trains" in store.get_inbox()
    (notes_dir / "inbox.md").unlink()
    assert store.get_inbox() == "inbox is empty"
