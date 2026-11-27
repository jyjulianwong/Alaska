"""Read-only access to the digest notes. Pure logic, no MCP — see server.py for wiring.

Every public method takes the raw string a model sent, validates it, and returns
concise text capped at `max_chars` (~2,000 tokens). Errors come back as text the
model can act on ("expected YYYY-MM-DD ..."), never as exceptions, because an MCP
tool error is less useful to the model than a plain explanation.
"""

from collections.abc import Callable
from datetime import date
from pathlib import Path

from alaska.common.markdown import get_section, split_front_matter
from alaska.common.notes_paths import (
    DAILY_DIR,
    WEEKLY_DIR,
    IsoWeek,
    daily_path,
    inbox_path,
    parse_date,
    parse_week,
    weekly_path,
)

NO_NOTES = "no notes"
_TRUNCATED = "\n\n[truncated]"


class NotesStore:
    def __init__(self, notes_dir: Path, today: Callable[[], date], max_chars: int = 8000) -> None:
        self._notes_dir = notes_dir.resolve()
        self._today = today
        self._max_chars = max_chars

    # ------------------------------------------------------------------ tools

    def get_day(self, value: str) -> str:
        try:
            day = parse_date(value)
        except ValueError as exc:
            return f"error: {exc}"
        text = self._read(daily_path(self._notes_dir, day))
        return self._cap(text) if text is not None else f"{NO_NOTES} for {day.isoformat()}"

    def get_week(self, value: str) -> str:
        try:
            week = parse_week(value, self._today())
        except ValueError as exc:
            return f"error: {exc}"

        weekly = self._read(weekly_path(self._notes_dir, week))
        if weekly is not None:
            return self._cap(weekly)

        # Weekly rollup not written yet (mid-week, or the Sunday job hasn't run):
        # fall back to that week's dailies, oldest first.
        parts = []
        for day in week.days():
            daily = self._read(daily_path(self._notes_dir, day))
            if daily is not None:
                _, body = split_front_matter(daily)
                parts.append(f"# {day.isoformat()} ({day:%A})\n\n{body.strip()}")
        if not parts:
            return f"{NO_NOTES} for {week}"
        header = f"(no weekly rollup for {week} yet; concatenated dailies)\n\n"
        return self._cap(header + "\n\n".join(parts))

    def list_recent(self, n: int = 14) -> str:
        n = max(1, min(int(n), 90))
        days = self._daily_dates()[:n]
        if not days:
            return NO_NOTES
        lines = []
        for day in days:
            text = self._read(daily_path(self._notes_dir, day)) or ""
            _, body = split_front_matter(text)
            summary = get_section(body, "Summary")
            first_line = summary.splitlines()[0] if summary else "(no summary)"
            lines.append(f"{day.isoformat()} ({day:%a}): {first_line}")
        return self._cap("\n".join(lines))

    def search_notes(self, query: str, limit: int = 5) -> str:
        needle = query.strip().lower()
        if len(needle) < 2:
            return "error: query must be at least 2 characters"
        limit = max(1, min(int(limit), 20))

        hits: list[str] = []
        # Newest first, dailies then weeklies — recent context is usually what's wanted.
        for path in self._all_note_files():
            text = self._read(path) or ""
            lowered = text.lower()
            index = lowered.find(needle)
            if index == -1:
                continue
            start = max(0, index - 120)
            end = min(len(text), index + len(needle) + 120)
            snippet = " ".join(text[start:end].split())
            hits.append(f"- {path.parent.name}/{path.name} ({path.stem}): …{snippet}…")
            if len(hits) >= limit:
                break
        if not hits:
            return f"no matches for {query!r}"
        return self._cap("\n".join(hits))

    def get_inbox(self) -> str:
        text = self._read(inbox_path(self._notes_dir))
        return self._cap(text) if text else "inbox is empty"

    # --------------------------------------------------------------- helpers

    def _read(self, path: Path) -> str | None:
        # Defence in depth: paths are always built from validated dates/weeks, but
        # refuse anything that resolves outside notes_dir (e.g. a planted symlink).
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(self._notes_dir) or not resolved_path.is_file():
            return None
        return resolved_path.read_text(encoding="utf-8")

    def _daily_dates(self) -> list[date]:
        found = []
        for path in (self._notes_dir / DAILY_DIR).glob("*.md"):
            try:
                found.append(parse_date(path.stem))
            except ValueError:
                continue
        return sorted(found, reverse=True)

    def _weeks(self) -> list[IsoWeek]:
        found = []
        for path in (self._notes_dir / WEEKLY_DIR).glob("*.md"):
            try:
                found.append(parse_week(path.stem, self._today()))
            except ValueError:
                continue
        return sorted(found, reverse=True)

    def _all_note_files(self) -> list[Path]:
        return [daily_path(self._notes_dir, d) for d in self._daily_dates()] + [
            weekly_path(self._notes_dir, w) for w in self._weeks()
        ]

    def _cap(self, text: str) -> str:
        if len(text) <= self._max_chars:
            return text
        return text[: self._max_chars - len(_TRUNCATED)] + _TRUNCATED
