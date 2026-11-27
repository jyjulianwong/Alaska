import os
import shutil
from datetime import date
from pathlib import Path

import pytest

# Never let a developer's real .env leak into the test suite.
os.environ.setdefault("ALASKA_NOTES_DIR", "/nonexistent")

FIXTURE_NOTES_DIR = Path(__file__).parent / "fixtures" / "notes"

PERSONA_DIR = Path(__file__).parents[1] / "persona"
# The committed template always; the owner's git-ignored persona.md when present
# (it's what the services read, so a broken Home line or space YAML should fail here,
# not in a container crash loop).
PERSONA_FILES = [
    pytest.param(path, id=path.name)
    for path in (PERSONA_DIR / "persona-template.md", PERSONA_DIR / "persona.md")
    if path.exists()
]
# Thursday of ISO week 2026-W48 (Mon 23 Nov – Sun 29 Nov).
TODAY = date(2026, 11, 26)


@pytest.fixture
def notes_dir(tmp_path: Path) -> Path:
    """A writable copy of the fixture notes."""
    target_dir = tmp_path / "notes"
    shutil.copytree(FIXTURE_NOTES_DIR, target_dir)
    return target_dir
