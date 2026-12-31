"""Open-Meteo geocoding and current-weather lookup."""

from __future__ import annotations

import json
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen


GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_SECONDS = 10

WEATHER_CODES = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow fall",
    73: "moderate snow fall",
    75: "heavy snow fall",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


class WeatherLookupError(ValueError):
    """Raised when a location or the Open-Meteo request cannot be resolved."""


def _read_json(url: str) -> dict:
    try:
        with urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except TimeoutError as exc:
        raise WeatherLookupError("Open-Meteo request timed out.") from exc
    except (URLError, OSError) as exc:
        raise WeatherLookupError(
            f"Open-Meteo network request failed ({type(exc).__name__})."
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WeatherLookupError("Open-Meteo returned an invalid response.") from exc
    if not isinstance(payload, dict):
        raise WeatherLookupError("Open-Meteo returned an invalid response.")
    return payload


def _normalize_location(location: str) -> str:
    if not isinstance(location, str):
        raise WeatherLookupError("Location must be text.")
    cleaned = location.strip()
    if not cleaned:
        raise WeatherLookupError("Location cannot be empty.")
    if cleaned.casefold() in {"bangalore", "banglore"}:
        return "Bengaluru"
    return cleaned


def get_current_weather(location: str) -> str:
    """Return current weather observations and the Open-Meteo source."""
    normalized = _normalize_location(location)
    geocoding = _read_json(
        f"{GEOCODING_URL}?{urlencode({'name': normalized, 'count': 1, 'language': 'en', 'format': 'json'})}"
    )
    results = geocoding.get("results") or []
    if not results:
        raise WeatherLookupError(f"Open-Meteo could not find a location named {normalized!r}.")

    place = results[0]
    if not isinstance(place, dict):
        raise WeatherLookupError("Open-Meteo returned invalid location details.")
    query = {
        "latitude": place.get("latitude"),
        "longitude": place.get("longitude"),
        "current": (
            "temperature_2m,relative_humidity_2m,apparent_temperature,"
            "is_day,precipitation,weather_code,wind_speed_10m,wind_direction_10m"
        ),
        "timezone": "auto",
    }
    if query["latitude"] is None or query["longitude"] is None:
        raise WeatherLookupError("Open-Meteo returned incomplete location coordinates.")
    forecast = _read_json(f"{FORECAST_URL}?{urlencode(query)}")
    current = forecast.get("current")
    if not isinstance(current, dict):
        raise WeatherLookupError("Open-Meteo did not return current observations.")
    if current.get("time") is None or current.get("temperature_2m") is None:
        raise WeatherLookupError("Open-Meteo returned incomplete current observations.")

    units = forecast.get("current_units") or {}
    location_parts = [place.get("name"), place.get("admin1"), place.get("country")]
    display_location = ", ".join(part for part in location_parts if part)
    weather_code = current.get("weather_code")
    description = WEATHER_CODES.get(weather_code, "unknown conditions")
    observation_time = current.get("time", "time unavailable")
    return (
        f"Current weather for {display_location} (Open-Meteo, observed {observation_time}): "
        f"{description}; temperature {current.get('temperature_2m')} "
        f"{units.get('temperature_2m', '°C')}; feels like "
        f"{current.get('apparent_temperature')} {units.get('apparent_temperature', '°C')}; "
        f"relative humidity {current.get('relative_humidity_2m')} "
        f"{units.get('relative_humidity_2m', '%')}; precipitation "
        f"{current.get('precipitation')} {units.get('precipitation', 'mm')}; "
        f"wind {current.get('wind_speed_10m')} {units.get('wind_speed_10m', 'km/h')} "
        f"from {current.get('wind_direction_10m')}°."
    )
