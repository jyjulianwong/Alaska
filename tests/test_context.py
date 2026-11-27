"""Time and weather tools, against real Open-Meteo responses recorded on 2026-11-27."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from alaska.context.clock import describe_time
from alaska.context.geo import Geocoder, LocationError, Place
from alaska.context.weather import WeatherClient, format_forecast

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "open_meteo"
GEO_URL = "https://geo.test/v1"
FORECAST_URL = "https://fc.test/v1"
LONDON = Place("London, England, United Kingdom", 51.5085, -0.1257, "Europe/London")


def _fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES_DIR / name).read_text())
    return data


class FakeOpenMeteo:
    """httpx transport serving the recorded fixtures and counting requests."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "geo.test":
            if request.url.params["name"].lower() == "manchester":
                return httpx.Response(200, json=_fixture("geocode_manchester.json"))
            return httpx.Response(200, json={})  # Open-Meteo: no "results" key
        if request.url.host == "fc.test":
            return httpx.Response(200, json=_fixture("forecast_london.json"))
        return httpx.Response(404)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ------------------------------------------------------------------ geocoding


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Manchester", "Manchester, England, United Kingdom"),
        ("manchester, uk", "Manchester, England, United Kingdom"),
        ("Manchester, GB", "Manchester, England, United Kingdom"),
        ("Manchester, New Hampshire", "Manchester, New Hampshire, United States"),
        ("Manchester, USA, Iowa", "Manchester, Iowa, United States"),
    ],
)
def test_geocode_disambiguates_with_qualifiers(query: str, expected: str) -> None:
    fake = FakeOpenMeteo()
    place = _run(Geocoder(fake.client(), GEO_URL).resolve(query))
    assert place.name == expected
    assert fake.requests[0].url.params["name"].lower() == "manchester"


def test_geocode_caches() -> None:
    fake = FakeOpenMeteo()
    geocoder = Geocoder(fake.client(), GEO_URL)
    first = _run(geocoder.resolve("Manchester, UK"))
    second = _run(geocoder.resolve("  manchester,   UK "))
    assert first == second and first.timezone == "Europe/London"
    assert len(fake.requests) == 1


def test_geocode_coordinates_skip_the_api() -> None:
    fake = FakeOpenMeteo()
    place = _run(Geocoder(fake.client(), GEO_URL).resolve("51.5, -0.12"))
    assert (place.latitude, place.longitude, place.timezone) == (51.5, -0.12, "")
    assert fake.requests == []


@pytest.mark.parametrize("query", ["Atlantis", "Manchester, France", "", "95.0, 10.0"])
def test_geocode_errors(query: str) -> None:
    with pytest.raises(LocationError):
        _run(Geocoder(FakeOpenMeteo().client(), GEO_URL).resolve(query))


# ---------------------------------------------------------------------- clock


def test_describe_time_winter_and_summer() -> None:
    winter = describe_time(LONDON.name, "Europe/London", datetime(2026, 11, 27, 14, 5, tzinfo=UTC))
    assert winter.startswith("Friday 27 November 2026, 14:05 GMT (UTC+00:00) in London")
    assert "ISO week 2026-W48" in winter and "afternoon" in winter

    summer = describe_time(LONDON.name, "Europe/London", datetime(2026, 7, 1, 21, 30, tzinfo=UTC))
    assert "22:30 BST (UTC+01:00)" in summer and "night" in summer


def test_describe_time_other_zone_crosses_midnight() -> None:
    text = describe_time("Tokyo, Japan", "Asia/Tokyo", datetime(2026, 11, 27, 16, 0, tzinfo=UTC))
    assert text.startswith("Saturday 28 November 2026, 01:00 JST (UTC+09:00)")


def test_describe_time_bad_zone() -> None:
    with pytest.raises(ValueError):
        describe_time("Nowhere", "Mars/Olympus_Mons", datetime.now(UTC))


# -------------------------------------------------------------------- weather


def test_format_forecast_from_recorded_response() -> None:
    text = format_forecast(LONDON.name, _fixture("forecast_london.json"), days=2)
    lines = text.splitlines()
    assert lines[0] == "Weather in London, England, United Kingdom (as of 01:00 GMT, local time):"
    # current: 2.1°C, feels -2.2°C, overcast (code 3), 8.1 mph from 118° (SE), 72%
    assert lines[1] == "Now: 2°C, feels like -2°C. Overcast. Wind 8 mph from the SE. Humidity 72%."
    assert lines[2].startswith("Next hours: 02:00 ")
    assert lines[2].count("·") == 5  # six hours
    assert lines[3].startswith("Today Fri 27 Nov: 2°C to 4°C, light drizzle, 42% chance of rain")
    assert "Sunrise 07:37, sunset 15:58." in lines[3]
    assert lines[4].startswith("Tomorrow Sat 28 Nov: 4°C to 11°C, light rain, 99% chance")
    assert lines[-1] == "Source: Open-Meteo."


def test_weather_client_params_and_cache() -> None:
    fake = FakeOpenMeteo()
    client = WeatherClient(fake.client(), FORECAST_URL, wind_speed_unit="kmh", cache_seconds=600)
    _run(client.forecast(LONDON, 3))
    _run(client.forecast(LONDON, 3))
    assert len(fake.requests) == 1
    params = fake.requests[0].url.params
    assert params["timezone"] == "Europe/London"
    assert params["forecast_days"] == "3"
    assert params["wind_speed_unit"] == "kmh"
    _run(client.forecast(LONDON, 1))  # different horizon → new request
    assert len(fake.requests) == 2
