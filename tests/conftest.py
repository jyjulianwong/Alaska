import os
import shutil
from datetime import date
from pathlib import Path

import pytest

# Never let a developer's real .env leak into the test suite.
os.environ.setdefault("ALASKA_NOTES_DIR", "/nonexistent")

FIXTURE_NOTES_DIR = Path(__file__).parent / "fixtures" / "notes"

PERSONA_DIR = Path(__file__).parents[1] / "persona"
# The committed template always; every registered user's own git-ignored
# persona/<email>.md when present (each is what the services read, so a broken
# Home line or space YAML should fail here, not in a container crash loop). Never
# read by content below — only parsed/round-tripped, same as .claude/settings.json's
# deny rule (Read(**/persona/*@*.md)) assumes.
PERSONA_FILES = [
    pytest.param(path, id=path.name)
    for path in [PERSONA_DIR / "persona-template.md", *sorted(PERSONA_DIR.glob("*@*.md"))]
    if path.exists()
]
# Thursday of ISO week 2026-W48 (Mon 23 Nov – Sun 29 Nov).
TODAY = date(2026, 11, 26)

# The one user most tests act as. Multi-user isolation tests use a second email
# alongside this one (see test_server.py).
TEST_USER_EMAIL = "owner@example.com"


@pytest.fixture
def notes_root(tmp_path: Path) -> Path:
    """The root directory holding every user's own notes subdirectory — what
    Settings.notes_dir / NotesStore(notes_root=...) now points at."""
    return tmp_path / "notes"


@pytest.fixture
def notes_dir(notes_root: Path) -> Path:
    """A writable copy of the fixture notes, as TEST_USER_EMAIL's own subdirectory."""
    target_dir = notes_root / TEST_USER_EMAIL
    shutil.copytree(FIXTURE_NOTES_DIR, target_dir)
    return target_dir
