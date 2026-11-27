from datetime import UTC, date
from pathlib import Path

import pytest

from alaska.common.markdown import get_section, render_front_matter, split_front_matter
from alaska.common.notes_paths import (
    IsoWeek,
    daily_path,
    day_bounds,
    parse_date,
    parse_week,
    weekly_path,
)
from tests.conftest import TODAY


@pytest.mark.parametrize("bad", ["2026-1-01", "../etc/passwd", "2026-13-01", "", "20261126"])
def test_parse_date_rejects_bad_input(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_date(bad)


def test_parse_week_relative_and_absolute() -> None:
    assert parse_week("this", TODAY) == IsoWeek(2026, 48)
    assert parse_week("LAST", TODAY) == IsoWeek(2026, 47)
    assert parse_week("2026-w05", TODAY) == IsoWeek(2026, 5)


@pytest.mark.parametrize("bad", ["2026-W54", "2026-48", "W48", "../2026-W48", "2026-W00"])
def test_parse_week_rejects_bad_input(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_week(bad, TODAY)


def test_iso_week_across_year_boundary() -> None:
    # 1 Jan 2027 is a Friday, so it belongs to 2026-W53.
    assert IsoWeek.of(date(2027, 1, 1)) == IsoWeek(2026, 53)
    assert IsoWeek(2027, 1).previous() == IsoWeek(2026, 53)
    assert str(IsoWeek(2026, 5)) == "2026-W05"


def test_day_bounds_handle_dst() -> None:
    # UK clocks go back on Sunday 25 October 2026: a 25-hour day.
    # (Aware datetimes sharing a tzinfo subtract as wall-clock time, so compare in UTC.)
    start, end = day_bounds(date(2026, 10, 25), "Europe/London")
    assert (end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() == 25 * 3600
    assert start.astimezone(UTC).hour == 23  # 00:00 BST = 23:00 UTC the day before
    assert end.astimezone(UTC).hour == 0  # 00:00 GMT = 00:00 UTC


def test_paths() -> None:
    root = Path("/n")
    assert daily_path(root, date(2026, 11, 26)) == Path("/n/daily/2026-11-26.md")
    assert weekly_path(root, IsoWeek(2026, 48)) == Path("/n/weekly/2026-W48.md")


def test_front_matter_round_trip() -> None:
    text = render_front_matter({"date": "2026-11-26", "conversations": 3}) + "## Summary\nHi\n"
    fields, body = split_front_matter(text)
    assert fields == {"date": "2026-11-26", "conversations": "3"}
    assert get_section(body, "summary") == "Hi"
    assert split_front_matter("no front matter") == ({}, "no front matter")
