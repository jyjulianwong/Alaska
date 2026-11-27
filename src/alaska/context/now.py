"""The `now` memory entry: local date, time and weather at home, always in context.

LibreChat injects memory entries into the *dynamic* tail of the system prompt on
every request, after the cacheable persona (LibreChat v0.8.9: client.js
formatMemoryContext → additional_instructions). Refreshing this one entry every
few minutes therefore puts live context in front of the model on every message
without touching the persona or its prompt cache.

The `scheduler` service (every 10 minutes, and within a minute of the Mac waking)
and `alaska-digest now` call `refresh_now`.
"""

import logging
from collections.abc import Callable
from datetime import datetime

import httpx

from alaska.context.clock import describe_time_brief
from alaska.context.geo import Geocoder, Place
from alaska.context.weather import WeatherClient, format_brief

logger = logging.getLogger(__name__)

KEY_NOW = "now"
REFRESH_MINUTES = 10


def build_now_value(place: Place, now_utc: datetime, forecast: dict[str, object] | None) -> str:
    """e.g. "Fri 27 Nov 2026, 14:10 GMT (UTC+00:00), afternoon, in London, England,
    United Kingdom. Weather: 9°C (feels 6°C), light rain, … Refreshed every 10 min."
    """
    when = describe_time_brief(place.timezone, now_utc)
    weather = format_brief(forecast) if forecast else "unavailable right now."
    return (
        f"{when}, in {place.name}. Weather: {weather} "
        f"(Refreshed every {REFRESH_MINUTES} min; call get_local_time for the exact minute.)"
    )


async def refresh_now(
    location: str,
    http: httpx.AsyncClient,
    geocoding_url: str,
    forecast_url: str,
    *,
    temperature_unit: str,
    wind_speed_unit: str,
    now: Callable[[], datetime],
) -> str:
    """Builds the `now` value. Weather failures degrade to "unavailable" — the time
    alone is still worth refreshing; geocoding failures raise (nothing to say)."""
    place = await Geocoder(http, geocoding_url).resolve(location)
    weather = WeatherClient(
        http,
        forecast_url,
        temperature_unit=temperature_unit,
        wind_speed_unit=wind_speed_unit,
        cache_seconds=0,
    )
    forecast: dict[str, object] | None
    try:
        forecast = await weather.forecast(place, 2)
    except httpx.HTTPError as exc:
        logger.warning("weather unavailable for `now`", extra={"data": {"error": str(exc)}})
        forecast = None
    if not place.timezone:
        if forecast is None:
            raise RuntimeError("raw coordinates need the forecast API to resolve a timezone")
        place = Place(place.name, place.latitude, place.longitude, str(forecast["timezone"]))
    return build_now_value(place, now(), forecast)
