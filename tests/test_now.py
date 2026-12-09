"""The always-in-context `now` memory entry: home location, formatting, refresh, CLI."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import mongomock
import pytest
from bson import ObjectId

from alaska.context.geo import Place
from alaska.context.home import HomeLocationError, home_location, parse_home
from alaska.context.now import KEY_NOW, build_now_value, refresh_now
from alaska.context.weather import format_brief
from alaska.digest import __main__ as cli
from alaska.librechat.db import count_tokens
from tests.conftest import PERSONA_FILES
from tests.test_context import FakeOpenMeteo, _fixture

LONDON = Place("London, England, United Kingdom", 51.5085, -0.1257, "Europe/London")
NOON_ISH = datetime(2026, 11, 27, 14, 10, tzinfo=UTC)


# ---------------------------------------------------------------- home location


@pytest.mark.parametrize(
    "line",
    [
        "Home: **London, United Kingdom**",
        "Home: London, United Kingdom",
        "Home:   ** London, United Kingdom **  ",
    ],
)
def test_parse_home(line: str) -> None:
    assert parse_home(f"# Where you are\n\n{line}\n\nMore text.") == "London, United Kingdom"


@pytest.mark.parametrize("persona_path", PERSONA_FILES)
def test_persona_has_a_parsable_home(persona_path: Path) -> None:
    # Guards against an edit silently breaking the `now` refresher.
    assert parse_home(persona_path.read_text()).count(",") >= 1


def test_home_location_override_and_errors(tmp_path: Path) -> None:
    persona_path = tmp_path / "p.md"
    persona_path.write_text("Home: **Leeds, United Kingdom**")
    assert home_location("", persona_path) == "Leeds, United Kingdom"
    assert home_location(" Tokyo, Japan ", persona_path) == "Tokyo, Japan"
    with pytest.raises(HomeLocationError):
        home_location("", tmp_path / "missing.md")
    persona_path.write_text("no home line here")
    with pytest.raises(HomeLocationError):
        home_location("", persona_path)


# ------------------------------------------------------------------- formatting


def test_format_brief_is_compact() -> None:
    text = format_brief(_fixture("forecast_london.json"))
    assert text.startswith("2°C (feels -2°C), overcast, wind 8 mph SE.")
    assert "Today: 2°C to 4°C, light drizzle, 42% chance of rain; sunset 15:58." in text
    assert "Tomorrow: 4°C to 11°C, light rain, 99% chance of rain." in text
    assert "Humidity" not in text and "Source" not in text


def test_build_now_value() -> None:
    value = build_now_value(LONDON, NOON_ISH, _fixture("forecast_london.json"))
    assert value.startswith(
        "Fri 27 Nov 2026, 14:10 GMT (UTC+00:00), afternoon, in London, England, United "
        "Kingdom. Weather: 2°C"
    )
    assert value.endswith("call get_local_time for the exact minute.)")
    # It's injected into every request, so it must stay small.
    assert count_tokens(value) < 150


def test_build_now_value_without_weather() -> None:
    value = build_now_value(LONDON, NOON_ISH, None)
    assert "Weather: unavailable right now." in value


# ---------------------------------------------------------------------- refresh


def _refresh(fake: Any, location: str) -> str:
    async def go() -> str:
        return await refresh_now(
            location,
            fake.client(),
            "https://geo.test/v1",
            "https://fc.test/v1",
            temperature_unit="celsius",
            wind_speed_unit="mph",
            now=lambda: NOON_ISH,
        )

    result: str = asyncio.run(go())
    return result


def test_refresh_now_fetches_two_days_uncached() -> None:
    fake = FakeOpenMeteo()
    value = _refresh(fake, "Manchester, UK")
    assert value.startswith("Fri 27 Nov 2026, 14:10 GMT")
    assert "in Manchester, England, United Kingdom" in value
    forecast = [r for r in fake.requests if r.url.host == "fc.test"]
    assert forecast[0].url.params["forecast_days"] == "2"


def test_refresh_now_survives_weather_outage() -> None:
    class WeatherDown(FakeOpenMeteo):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.host == "fc.test":
                return httpx.Response(503)
            return super().__call__(request)

    value = _refresh(WeatherDown(), "Manchester, UK")
    assert "14:10 GMT" in value and "Weather: unavailable right now." in value


# -------------------------------------------------------------------------- CLI


def test_cli_now_writes_memory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    owner = ObjectId()
    client: Any = mongomock.MongoClient()
    client["LibreChat"]["users"].insert_one({"_id": owner, "email": "owner@example.com"})
    monkeypatch.setattr(cli, "_mongo", lambda settings: client)
    monkeypatch.setattr(cli, "_http_client", lambda: FakeOpenMeteo().client())
    persona_dir = tmp_path / "persona"
    persona_dir.mkdir()
    (persona_dir / "owner@example.com.md").write_text("Home: **Manchester, United Kingdom**")
    monkeypatch.setenv("ALASKA_PERSONA_DIR", str(persona_dir))
    monkeypatch.setenv("ALASKA_AGENT_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("ALASKA_OPEN_METEO_GEOCODING_URL", "https://geo.test/v1")
    monkeypatch.setenv("ALASKA_OPEN_METEO_FORECAST_URL", "https://fc.test/v1")

    assert cli.main(["now"]) == 0
    doc = client["LibreChat"]["memoryentries"].find_one({"key": KEY_NOW})
    assert doc is not None and doc["userId"] == owner
    assert "in Manchester, England, United Kingdom. Weather:" in doc["value"]
    assert doc["tokenCount"] == count_tokens(doc["value"])


def test_cli_now_fails_without_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ALASKA_PERSONA_DIR", str(tmp_path))  # no <email>.md inside
    monkeypatch.setenv("ALASKA_AGENT_OWNER_EMAIL", "owner@example.com")
    assert cli.main(["now"]) == 1


def test_cli_now_before_registration_is_not_ready(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client: Any = mongomock.MongoClient()  # no users yet
    monkeypatch.setattr(cli, "_mongo", lambda settings: client)
    monkeypatch.setattr(cli, "_http_client", lambda: FakeOpenMeteo().client())
    persona_dir = tmp_path / "persona"
    persona_dir.mkdir()
    (persona_dir / "owner@example.com.md").write_text("Home: **Manchester, United Kingdom**")
    monkeypatch.setenv("ALASKA_PERSONA_DIR", str(persona_dir))
    monkeypatch.setenv("ALASKA_AGENT_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("ALASKA_OPEN_METEO_GEOCODING_URL", "https://geo.test/v1")
    monkeypatch.setenv("ALASKA_OPEN_METEO_FORECAST_URL", "https://fc.test/v1")
    assert cli.main(["now"]) == cli.EXIT_NOT_READY
