from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude=28.4744&longitude=77.5040"
    "&current=temperature_2m"
    "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
    "&timezone=Asia%2FKolkata&forecast_days=1"
)
AQI_URL = (
    "https://air-quality-api.open-meteo.com/v1/air-quality"
    "?latitude=28.4744&longitude=77.5040"
    "&current=us_aqi&timezone=Asia%2FKolkata"
)


def aqi_label_and_tip(aqi: int | float) -> tuple[str, str]:
    """Map US AQI value to a human-readable label and short actionable tip."""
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


def _fetch_forecast(timeout: int = 8) -> dict[str, Any] | None:
    try:
        resp = requests.get(FORECAST_URL, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        current = data.get("current", {})
        daily = data.get("daily", {})
        temp = current.get("temperature_2m")
        if temp is None:
            return None
        rain_list = daily.get("precipitation_probability_max") or [0]
        tmax_list = daily.get("temperature_2m_max") or [temp]
        tmin_list = daily.get("temperature_2m_min") or [temp]
        return {
            "temp": round(float(temp)),
            "temp_max": round(float(tmax_list[0])),
            "temp_min": round(float(tmin_list[0])),
            "rain_prob": int(round(float(rain_list[0] or 0))),
        }
    except Exception:
        return None


def _fetch_aqi(timeout: int = 8) -> int | None:
    try:
        resp = requests.get(AQI_URL, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        val = data.get("current", {}).get("us_aqi")
        if val is None:
            return None
        return int(round(float(val)))
    except Exception:
        return None


def fetch_weather_and_aqi(timeout: int = 8) -> dict[str, Any] | None:
    """Fetch Greater Noida weather and US AQI concurrently from Open-Meteo."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_weather = pool.submit(_fetch_forecast, timeout)
        f_aqi = pool.submit(_fetch_aqi, timeout)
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
