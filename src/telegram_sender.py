from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import os
from typing import Any
from zoneinfo import ZoneInfo

import requests

TELEGRAM_MAX_LENGTH = 4096
TODAY_BUTTON_TEXT = "📰 Today's update"
MAIN_REPLY_KEYBOARD: dict[str, Any] = {
    "keyboard": [[{"text": TODAY_BUTTON_TEXT}]],
    "resize_keyboard": True,
    "is_persistent": True,
}


def escape_html(text: str) -> str:
    """Escape &, <, and > for Telegram HTML parse_mode."""
    return html.escape(text or "", quote=False)


def escape_url(url: str) -> str:
    """Escape quotes and HTML-sensitive characters in href URLs."""
    cleaned = (url or "").strip().replace("\n", "").replace("\r", "")
    return (
        cleaned.replace("&", "&amp;")
        .replace('"', "%22")
        .replace("'", "%27")
        .replace("<", "%3C")
        .replace(">", "%3E")
    )


def get_ist_date_str() -> str:
    """Return today's date in Asia/Kolkata formatted as 'DD MMM YYYY'."""
    try:
        ist_tz = ZoneInfo("Asia/Kolkata")
    except Exception:
        ist_tz = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist_tz).strftime("%d %b %Y")


def format_briefing_message(
    summary_data: dict[str, list[dict[str, Any]]],
    user: dict[str, Any],
    weather: dict[str, Any] | None = None,
) -> str:
    """Format the briefing into the exact Telegram HTML layout."""
    name = escape_html(str(user.get("name", "Ajeet")))
    place_raw = str(user.get("place", "Greater Noida")).strip() or "Greater Noida"
    place_escaped = escape_html(place_raw)
    date_str = get_ist_date_str()

    if "delhi ncr" in place_raw.lower():
        local_header = place_escaped
    else:
        local_header = f"{place_escaped} &amp; Delhi NCR"

    lines: list[str] = [
        f"☀️ <b>Good morning {name}, these are today's news headlines</b> — {date_str}",
    ]

    if weather and "temp" in weather:
        temp = weather["temp"]
        rain_prob = weather.get("rain_prob", 0)
        if "aqi" in weather:
            aqi_val = weather["aqi"]
            aqi_label = escape_html(str(weather.get("aqi_label", "")))
            tip = escape_html(str(weather.get("tip", "")))
            lines.append(
                f"🌤 <b>{place_escaped}:</b> {temp}°C, {rain_prob}% rain · "
                f"AQI {aqi_val} ({aqi_label}) — {tip}"
            )
        else:
            lines.append(f"🌤 <b>{place_escaped}:</b> {temp}°C, {rain_prob}% rain")

    lines.extend(["", "🚀 <b>Top Tech &amp; AI Headlines</b>"])
    tech_items = summary_data.get("tech", [])
    if tech_items:
        for item in tech_items[:10]:
            title = escape_html(str(item.get("title", "")))
            summary = escape_html(str(item.get("summary", "")))
            url = escape_url(str(item.get("url", "")))
            lines.append("")
            lines.append(f"• <b>{title}</b>")
            lines.append(f'  {summary} (<a href="{url}">Read</a>)')
    else:
        lines.append("")
        lines.append("No major tech headlines fetched today.")

    lines.extend(["", f"📍 <b>{local_header}: Tech Events &amp; Opportunities</b>"])
    local_items = summary_data.get("local", [])
    if local_items:
        for item in local_items[:4]:
            title = escape_html(str(item.get("title", "")))
            summary = escape_html(str(item.get("summary", "")))
            url = escape_url(str(item.get("url", "")))
            lines.append("")
            lines.append(f"• <b>{title}</b>")
            lines.append(f'  {summary} (<a href="{url}">Details</a>)')
    else:
        lines.append("")
        lines.append("No new major local tech events detected today.")

    return "\n".join(lines)


def split_message(text: str, max_length: int = TELEGRAM_MAX_LENGTH) -> list[str]:
    """Split a long message on bullet or line boundaries without exceeding max_length."""
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    blocks = text.split("\n• ")
    units: list[str] = [blocks[0]] + [f"• {b}" for b in blocks[1:]]

    current = ""
    for unit in units:
        separator = "\n" if current else ""
        if len(current) + len(separator) + len(unit) <= max_length:
            current = f"{current}{separator}{unit}"
        else:
            if current:
                chunks.append(current)
                current = ""
            if len(unit) <= max_length:
                current = unit
            else:
                for line in unit.splitlines():
                    line_sep = "\n" if current else ""
                    if len(current) + len(line_sep) + len(line) <= max_length:
                        current = f"{current}{line_sep}{line}"
                    else:
                        if current:
                            chunks.append(current)
                            current = ""
                        while len(line) > max_length:
                            chunks.append(line[:max_length])
                            line = line[max_length:]
                        current = line

    if current:
        chunks.append(current)
    return chunks


def send_telegram_message(
    chat_id: str | int,
    text: str,
    parse_mode: str | None = "HTML",
    reply_markup: dict[str, Any] | None = None,
    timeout: int = 10,
) -> bool:
    """Send one or more Telegram messages (auto-chunked) to chat_id."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not chat_id:
        return False

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    chunks = split_message(text, TELEGRAM_MAX_LENGTH)
    all_ok = True

    for i, chunk in enumerate(chunks):
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": chunk,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup and i == len(chunks) - 1:
            payload["reply_markup"] = reply_markup

        try:
            resp = requests.post(api_url, json=payload, timeout=timeout)
            if resp.status_code != 200:
                all_ok = False
        except Exception:
            all_ok = False

    return all_ok


def get_updates(
    offset: int | None = None,
    timeout: int = 25,
) -> list[dict[str, Any]]:
    """Long-poll Telegram getUpdates."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return []

    params: dict[str, Any] = {
        "timeout": timeout,
        "allowed_updates": '["message"]',
    }
    if offset is not None:
        params["offset"] = offset

    try:
        resp = requests.get(
            f"https://api.telegram.org/bot{token}/getUpdates",
            params=params,
            timeout=timeout + 5,
        )
        resp.raise_for_status()
        payload = resp.json()
        results = payload.get("result")
        return results if isinstance(results, list) else []
    except Exception:
        return []


def delete_webhook(timeout: int = 10) -> bool:
    """Ensure any old webhook is removed before long-polling with getUpdates."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return False
    try:
        resp = requests.get(
            f"https://api.telegram.org/bot{token}/deleteWebhook",
            timeout=timeout,
        )
        return resp.status_code == 200
    except Exception:
        return False
