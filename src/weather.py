from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote_plus

import requests

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search?name={query}&count=1"
FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat}&longitude={lon}"
    "&current=temperature_2m"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
    "&timezone=Asia%2FKolkata&forecast_days=1"
)
AQI_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality"
    "?latitude={lat}&longitude={lon}"
    "&current=us_aqi&timezone=Asia%2FKolkata"
)


def aqi_label_and_tip(aqi: int | float) -> tuple[str, str]:
    """Map US AQI value to Good / Moderate / Poor / Very Poor / Severe and a short tip."""
    val = int(round(aqi))
    if val <= 50:
        return "Good", "great air for outdoor plans"
    if val <= 100:
        return "Moderate", "fine for most outdoor activities"
    if val <= 150:
        return "Poor", "limit prolonged outdoor exertion"
    if val <= 250:
        return "Very Poor", "carry a mask"
    return "Severe", "carry a mask & avoid outdoor exertion"


def geocode_place(place: str, timeout: int = 8) -> tuple[float, float, str] | None:
    """Resolve a place name to (lat, lon, resolved_name) via Open-Meteo geocoding."""
    cleaned = (place or "").strip()
    if not cleaned:
        return None
    try:
        resp = requests.get(
            GEOCODING_URL.format(query=quote_plus(cleaned)),
            timeout=timeout,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        if not results:
            return None
        top = results[0]
        return float(top["latitude"]), float(top["longitude"]), str(top.get("name") or cleaned)
    except Exception:
        return None


def _fetch_forecast(lat: float, lon: float, timeout: int = 8) -> dict[str, Any] | None:
    try:
        resp = requests.get(FORECAST_URL.format(lat=lat, lon=lon), timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        temp = (data.get("current") or {}).get("temperature_2m")
        if temp is None:
            return None
        rain_list = (data.get("daily") or {}).get("precipitation_probability_max") or [0]
        return {
            "temp": round(float(temp)),
            "rain_prob": int(round(float(rain_list[0] or 0))),
        }
    except Exception:
        return None


def _fetch_aqi(lat: float, lon: float, timeout: int = 8) -> int | None:
    try:
        resp = requests.get(AQI_URL.format(lat=lat, lon=lon), timeout=timeout)
        resp.raise_for_status()
        val = (resp.json().get("current") or {}).get("us_aqi")
        return int(round(float(val))) if val is not None else None
    except Exception:
        return None


def fetch_weather_and_aqi(
    lat: float = 28.4744,
    lon: float = 77.5040,
    timeout: int = 8,
) -> dict[str, Any] | None:
    """Fetch weather forecast and US AQI concurrently for (lat, lon)."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_weather = pool.submit(_fetch_forecast, lat, lon, timeout)
        f_aqi = pool.submit(_fetch_aqi, lat, lon, timeout)
        weather = f_weather.result()
        aqi = f_aqi.result()

    if not weather:
        return None

    result: dict[str, Any] = dict(weather)
    if aqi is not None:
        label, tip = aqi_label_and_tip(aqi)
        result["aqi"] = aqi
        result["aqi_label"] = label
        result["tip"] = tip
    return result
