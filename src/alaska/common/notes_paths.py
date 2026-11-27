"""Day/week arithmetic and note file paths, shared by the notes server and the digest.

Every path to a note is built here from a validated `date` or `IsoWeek` — never from
a caller-supplied string — which is what makes path traversal impossible: there is
no code path that joins user input onto `notes_dir`.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")

DAILY_DIR = "daily"
WEEKLY_DIR = "weekly"
INBOX_PATH = "inbox.md"  # relative to the notes dir


@dataclass(frozen=True, order=True)
class IsoWeek:
    year: int
    week: int

    def __post_init__(self) -> None:
        # Raises ValueError for e.g. 2026-W54, or W53 in a 52-week year.
        date.fromisocalendar(self.year, self.week, 1)

    def __str__(self) -> str:
        return f"{self.year}-W{self.week:02d}"

    @classmethod
    def of(cls, day: date) -> "IsoWeek":
        iso = day.isocalendar()
        return cls(iso.year, iso.week)

    def days(self) -> list[date]:
        monday = date.fromisocalendar(self.year, self.week, 1)
        return [monday + timedelta(days=i) for i in range(7)]

    def previous(self) -> "IsoWeek":
        return IsoWeek.of(self.days()[0] - timedelta(days=1))


def parse_date(value: str) -> date:
    """Parses a strict `YYYY-MM-DD` string. Raises ValueError on anything else."""
    if not _DATE_RE.match(value):
        raise ValueError(f"expected YYYY-MM-DD, got {value!r}")
    return date.fromisoformat(value)


def parse_week(value: str, today: date) -> IsoWeek:
    """Parses `YYYY-Www`, `"this"` or `"last"` (relative to `today`)."""
    normalised = value.strip().lower()
    if normalised == "this":
        return IsoWeek.of(today)
    if normalised == "last":
        return IsoWeek.of(today).previous()
    match = _WEEK_RE.match(value.strip().upper())
    if not match:
        raise ValueError(f'expected YYYY-Www, "this" or "last", got {value!r}')
    return IsoWeek(int(match.group(1)), int(match.group(2)))


def today_in(tz_name: str) -> date:
    return datetime.now(ZoneInfo(tz_name)).date()


def day_bounds(day: date, tz_name: str) -> tuple[datetime, datetime]:
    """Local midnight-to-midnight for `day`, as aware datetimes.

    Handles DST correctly: the clocks-change days are 23 or 25 hours long.
    """
    tz = ZoneInfo(tz_name)
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start, end


def daily_path(notes_dir: Path, day: date) -> Path:
    return notes_dir / DAILY_DIR / f"{day.isoformat()}.md"


def weekly_path(notes_dir: Path, week: IsoWeek) -> Path:
    return notes_dir / WEEKLY_DIR / f"{week}.md"


def inbox_path(notes_dir: Path) -> Path:
    return notes_dir / INBOX_PATH
