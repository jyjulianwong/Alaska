import os
from pathlib import Path

import pytest

from alaska.notes_mcp.notes import NotesStore
from tests.conftest import TEST_USER_EMAIL, TODAY


@pytest.fixture
def store(notes_root: Path) -> NotesStore:
    return NotesStore(notes_root, today=lambda: TODAY, max_chars=8000)


def test_get_day(store: NotesStore, notes_dir: Path) -> None:
    assert "Peak District" in store.get_day(TEST_USER_EMAIL, "2026-11-23")
    assert store.get_day(TEST_USER_EMAIL, "2026-11-24") == "no notes for 2026-11-24"


@pytest.mark.parametrize("bad", ["../../etc/passwd", "2026-11-23.md", "yesterday", "2026/11/23"])
def test_get_day_rejects_traversal_and_bad_formats(
    store: NotesStore, notes_dir: Path, bad: str
) -> None:
    assert store.get_day(TEST_USER_EMAIL, bad).startswith("error:")


def test_get_week_prefers_weekly_note(store: NotesStore, notes_dir: Path) -> None:
    assert "job applications" in store.get_week(TEST_USER_EMAIL, "last")
    assert "job applications" in store.get_week(TEST_USER_EMAIL, "2026-W47")


def test_get_week_falls_back_to_dailies(store: NotesStore, notes_dir: Path) -> None:
    result = store.get_week(TEST_USER_EMAIL, "this")
    assert result.startswith("(no weekly rollup for 2026-W48 yet")
    # Oldest first, front matter stripped.
    assert result.index("2026-11-23") < result.index("2026-11-25")
    assert "type: daily" not in result


def test_get_week_no_notes(store: NotesStore, notes_dir: Path) -> None:
    assert store.get_week(TEST_USER_EMAIL, "2026-W10") == "no notes for 2026-W10"
    assert store.get_week(TEST_USER_EMAIL, "2026-W99").startswith("error:")


def test_list_recent(store: NotesStore, notes_dir: Path) -> None:
    lines = store.list_recent(TEST_USER_EMAIL).splitlines()
    assert lines[0].startswith("2026-11-25 (Wed): The owner debugged")
    assert lines[1].startswith("2026-11-23 (Mon): The owner planned")
    assert len(store.list_recent(TEST_USER_EMAIL, 1).splitlines()) == 1


def test_search_notes(store: NotesStore, notes_dir: Path) -> None:
    result = store.search_notes(TEST_USER_EMAIL, "POTTERY")
    assert "daily/2026-11-25.md" in result
    assert "pottery class" in result.lower()
    assert store.search_notes(TEST_USER_EMAIL, "zebra") == "no matches for 'zebra'"
    assert store.search_notes(TEST_USER_EMAIL, "a").startswith("error:")


def test_search_notes_limit(store: NotesStore, notes_dir: Path) -> None:
    assert len(store.search_notes(TEST_USER_EMAIL, "owner", limit=1).splitlines()) == 1


def test_output_capped(notes_root: Path, notes_dir: Path) -> None:
    (notes_dir / "daily" / "2026-11-20.md").write_text("x" * 50_000)
    capped = NotesStore(notes_root, today=lambda: TODAY, max_chars=1000).get_day(
        TEST_USER_EMAIL, "2026-11-20"
    )
    assert len(capped) == 1000
    assert capped.endswith("[truncated]")


def test_symlink_outside_notes_dir_is_refused(
    notes_root: Path, notes_dir: Path, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.md"
    secret.write_text("TOP SECRET")
    os.symlink(secret, notes_dir / "daily" / "2026-11-21.md")
    store = NotesStore(notes_root, today=lambda: TODAY)
    assert store.get_day(TEST_USER_EMAIL, "2026-11-21") == "no notes for 2026-11-21"
    assert "TOP SECRET" not in store.search_notes(TEST_USER_EMAIL, "secret")


def test_get_inbox(store: NotesStore, notes_dir: Path) -> None:
    assert "Prefers trains" in store.get_inbox(TEST_USER_EMAIL)
    (notes_dir / "inbox.md").unlink()
    assert store.get_inbox(TEST_USER_EMAIL) == "inbox is empty"


def test_two_users_notes_are_isolated(notes_root: Path, notes_dir: Path) -> None:
    """The regression that actually matters: a second user's store never sees the
    first user's notes, even though both share the same NotesStore instance."""
    other_dir = notes_root / "other@example.com" / "daily"
    other_dir.mkdir(parents=True)
    (other_dir / "2026-11-23.md").write_text("---\ndate: 2026-11-23\n---\nOther user's secret.\n")

    store = NotesStore(notes_root, today=lambda: TODAY)
    assert "Peak District" in store.get_day(TEST_USER_EMAIL, "2026-11-23")
    other = store.get_day("other@example.com", "2026-11-23")
    assert "Other user's secret" in other
    assert "Peak District" not in other
    assert "Other user's secret" not in store.get_day(TEST_USER_EMAIL, "2026-11-23")
