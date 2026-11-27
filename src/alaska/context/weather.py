"""Current conditions and forecast from Open-Meteo (free, no key), as compact text.

Fetching (`WeatherClient`) and formatting (`format_forecast`) are separate so the
formatting can be tested against a recorded response.
"""

import time
from datetime import date
from typing import Any

import httpx

from alaska.context.geo import Place

# WMO weather interpretation codes, as documented by Open-Meteo.
WMO_CODES = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "freezing fog",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    56: "light freezing drizzle",
    57: "freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "light showers",
    81: "showers",
    82: "violent showers",
    85: "light snow showers",
    86: "snow showers",
    95: "thunderstorm",
    96: "thunderstorm with light hail",
    99: "thunderstorm with hail",
}
_COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
_WIND_UNITS = {"mp/h": "mph", "km/h": "km/h", "m/s": "m/s", "kn": "kn"}

_CURRENT = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,"
    "weather_code,wind_speed_10m,wind_direction_10m,is_day"
)
_HOURLY = "temperature_2m,precipitation_probability,weather_code"
_DAILY = (
    "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
    "precipitation_sum,sunrise,sunset,uv_index_max"
)
_NEXT_HOURS = 6


class WeatherClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        *,
        temperature_unit: str = "celsius",
        wind_speed_unit: str = "mph",
        cache_seconds: int = 600,
    ) -> None:
        self._http = http
        self._base = base_url.rstrip("/")
        self._units = {"temperature_unit": temperature_unit, "wind_speed_unit": wind_speed_unit}
        self._cache_seconds = cache_seconds
        self._cache: dict[tuple[float, float, int], tuple[float, dict[str, Any]]] = {}

    async def forecast(self, place: Place, days: int) -> dict[str, Any]:
        key = (round(place.latitude, 3), round(place.longitude, 3), days)
        cached = self._cache.get(key)
        if cached and time.monotonic() - cached[0] < self._cache_seconds:
            return cached[1]

        response = await self._http.get(
            f"{self._base}/forecast",
            params={
                "latitude": place.latitude,
                "longitude": place.longitude,
                "current": _CURRENT,
                "hourly": _HOURLY,
                "daily": _DAILY,
                "timezone": place.timezone or "auto",
                "forecast_days": days,
                **self._units,
            },
        )
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        self._cache[key] = (time.monotonic(), data)
        return data


def format_forecast(place_name: str, data: dict[str, Any], days: int) -> str:
    current = data["current"]
    units = data.get("current_units", {})
    temp_unit = units.get("temperature_2m", "°C")
    wind_unit = _WIND_UNITS.get(units.get("wind_speed_10m", ""), units.get("wind_speed_10m", ""))
    now_local = str(current["time"])  # local wall time, e.g. "2026-11-27T14:00"
    tz_abbr = data.get("timezone_abbreviation", "")

    lines = [f"Weather in {place_name} (as of {now_local[11:16]} {tz_abbr}, local time):"]
    lines.append(
        f"Now: {_t(current['temperature_2m'], temp_unit)}, "
        f"feels like {_t(current['apparent_temperature'], temp_unit)}. "
        f"{_describe(current['weather_code'], current.get('is_day', 1)).capitalize()}. "
        f"Wind {round(current['wind_speed_10m'])} {wind_unit} "
        f"from the {_compass(current['wind_direction_10m'])}. "
        f"Humidity {current['relative_humidity_2m']}%."
    )

    hourly = data.get("hourly", {})
    times: list[str] = hourly.get("time", [])
    upcoming = [i for i, t in enumerate(times) if t > now_local][:_NEXT_HOURS]
    if upcoming:
        parts = [
            f"{times[i][11:16]} {_t(hourly['temperature_2m'][i], temp_unit)} "
            f"{_describe(hourly['weather_code'][i])}"
            + _chance(hourly.get("precipitation_probability", [None] * len(times))[i])
            for i in upcoming
        ]
        lines.append("Next hours: " + " · ".join(parts) + ".")

    daily = data.get("daily", {})
    for i, day in enumerate(daily.get("time", [])[:days]):
        label = "Today" if i == 0 else ("Tomorrow" if i == 1 else "")
        heading = f"{label} {_day(day)}".strip()
        lines.append(
            f"{heading}: {_t(daily['temperature_2m_min'][i], temp_unit)} to "
            f"{_t(daily['temperature_2m_max'][i], temp_unit)}, "
            f"{_describe(daily['weather_code'][i])}"
            f"{_chance(daily['precipitation_probability_max'][i], long=True)}"
            f"{_rain(daily['precipitation_sum'][i])}. "
            f"Sunrise {daily['sunrise'][i][11:16]}, sunset {daily['sunset'][i][11:16]}"
            f"{_uv(daily['uv_index_max'][i])}."
        )

    lines.append("Source: Open-Meteo.")
    return "\n".join(lines)


def format_brief(data: dict[str, Any]) -> str:
    """One compact paragraph (~50 tokens) for the always-in-context `now` memory entry.

    Expects a forecast fetched with at least 2 days. Rounds and drops detail the tool
    output keeps (humidity, hour-by-hour, UV) because this rides on every request.
    """
    current = data["current"]
    units = data.get("current_units", {})
    temp_unit = units.get("temperature_2m", "°C")
    wind_unit = _WIND_UNITS.get(units.get("wind_speed_10m", ""), units.get("wind_speed_10m", ""))
    parts = [
        f"{_t(current['temperature_2m'], temp_unit)} "
        f"(feels {_t(current['apparent_temperature'], temp_unit)}), "
        f"{_describe(current['weather_code'], current.get('is_day', 1))}, "
        f"wind {round(current['wind_speed_10m'])} {wind_unit} "
        f"{_compass(current['wind_direction_10m'])}."
    ]

    hourly = data.get("hourly", {})
    times: list[str] = hourly.get("time", [])
    now_local = str(current["time"])
    soon = [
        p
        for t, p in zip(times, hourly.get("precipitation_probability", []), strict=False)
        if t > now_local and p is not None
    ][:3]
    if soon and max(soon) >= 30:
        parts.append(f"Rain chance next 3 hours up to {max(soon)}%.")

    daily = data.get("daily", {})
    for i, label in enumerate(("Today", "Tomorrow")):
        if i >= len(daily.get("time", [])):
            break
        text = (
            f"{label}: {_t(daily['temperature_2m_min'][i], temp_unit)} to "
            f"{_t(daily['temperature_2m_max'][i], temp_unit)}, "
            f"{_describe(daily['weather_code'][i])}"
            f"{_chance(daily['precipitation_probability_max'][i], long=True)}"
        )
        if i == 0:
            text += f"; sunset {daily['sunset'][i][11:16]}"
        parts.append(text + ".")
    return " ".join(parts)


def _t(value: float | None, unit: str) -> str:
    return "?" if value is None else f"{round(value)}{unit}"


_NIGHT = {0: "clear night", 1: "mostly clear night"}


def _describe(code: int | None, is_day: int = 1) -> str:
    if code is None:
        return "unknown"
    if not is_day and code in _NIGHT:
        return _NIGHT[code]
    return WMO_CODES.get(code, f"weather code {code}")


def _compass(degrees: float) -> str:
    return _COMPASS[round(degrees / 45) % 8]


def _chance(probability: int | None, long: bool = False) -> str:
    if probability is None or probability < 10:
        return ""
    return f", {probability}% chance of rain" if long else f" ({probability}%)"


def _rain(mm: float | None) -> str:
    return f" ({mm:.1f} mm)" if mm and mm >= 0.1 else ""


def _uv(index: float | None) -> str:
    if index is None or index < 3:
        return ""
    return f". UV index {round(index)}"


def _day(iso_date: str) -> str:
    d = date.fromisoformat(iso_date)
    return f"{d:%a} {d.day} {d:%b}"
