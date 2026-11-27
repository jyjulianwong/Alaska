"""Local time for a place. Pure: the caller supplies `now` (UTC)."""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def describe_time(place_label: str, timezone: str, now_utc: datetime) -> str:
    """e.g. "Thursday 27 November 2026, 14:05 GMT (UTC+00:00) in London, ...".

    Includes the ISO week and day-of-year cues the model tends to get wrong when
    left to its own arithmetic.
    """
    try:
        local = now_utc.astimezone(ZoneInfo(timezone))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone {timezone!r}") from exc

    offset = local.strftime("%z")
    offset = f"UTC{offset[:3]}:{offset[3:]}"
    iso = local.isocalendar()
    return (
        f"{local:%A} {local.day} {local:%B %Y}, {local:%H:%M} {local.tzname()} ({offset}) "
        f"in {place_label} [{timezone}]. ISO week {iso.year}-W{iso.week:02d}. "
        f"Part of day: {_part_of_day(local.hour)}."
    )


def describe_time_brief(timezone: str, now_utc: datetime) -> str:
    """e.g. "Fri 27 Nov 2026, 14:10 GMT (UTC+00:00), afternoon" — for the `now` memory."""
    try:
        local = now_utc.astimezone(ZoneInfo(timezone))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone {timezone!r}") from exc
    offset = local.strftime("%z")
    return (
        f"{local:%a} {local.day} {local:%b %Y}, {local:%H:%M} {local.tzname()} "
        f"(UTC{offset[:3]}:{offset[3:]}), {_part_of_day(local.hour)}"
    )


def _part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"
