from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import html
import os
from typing import Any
from zoneinfo import ZoneInfo

import requests

TELEGRAM_MAX_LENGTH = 4096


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


def get_ist_now() -> datetime:
    """Return current datetime in Asia/Kolkata."""
    try:
        ist_tz = ZoneInfo("Asia/Kolkata")
    except Exception:
        ist_tz = timezone(timedelta(hours=5, minutes=30))
    return datetime.now(ist_tz)


def get_ist_today() -> date:
    """Return today's date in Asia/Kolkata."""
    return get_ist_now().date()


def get_ist_date_str() -> str:
    """Return today's date in Asia/Kolkata formatted as 'DD MMM YYYY'."""
    return get_ist_now().strftime("%d %b %Y")


def format_briefing_message(
    summary_data: dict[str, list[dict[str, Any]]],
    profile: dict[str, Any],
    weather: dict[str, Any] | None = None,
    reminders: list[dict[str, Any]] | None = None,
) -> str:
    """Format the daily briefing into Telegram HTML."""
    name = escape_html(str(profile.get("name", "Ajeet")))
    date_str = get_ist_date_str()

    raw_location = str(profile.get("location", "Greater Noida, Delhi NCR")).strip()
    if raw_location.lower() == "greater noida, delhi ncr":
        location_label = "Greater Noida &amp; Delhi NCR"
    else:
        location_label = escape_html(raw_location)

    lines: list[str] = [
        f"☀️ <b>Hello {name}, these are today's news headlines</b> — {date_str}",
    ]

    if weather and "temp" in weather:
        temp = weather["temp"]
        rain_prob = weather.get("rain_prob", 0)
        if "aqi" in weather:
            aqi_val = weather["aqi"]
            aqi_label = escape_html(str(weather.get("aqi_label", "")))
            tip = escape_html(str(weather.get("tip", "")))
            lines.append(
                f"🌤 <b>Greater Noida:</b> {temp}°C, {rain_prob}% rain · "
                f"AQI {aqi_val} ({aqi_label}) — {tip}"
            )
        else:
            lines.append(f"🌤 <b>Greater Noida:</b> {temp}°C, {rain_prob}% rain")

    lines.extend(
        [
            "",
            "🚀 <b>Top Tech &amp; AI Headlines</b>",
        ]
    )

    tech_items = summary_data.get("tech", [])
    if tech_items:
        for item in tech_items:
            title = escape_html(str(item.get("title", "")))
            summary = escape_html(str(item.get("summary", "")))
            url = escape_url(str(item.get("url", "")))
            lines.append(f'• <b>{title}</b> — {summary} (<a href="{url}">Read</a>)')
    else:
        lines.append("No major tech headlines fetched today.")

    lines.extend(
        [
            "",
            f"📍 <b>{location_label}: Tech Events &amp; Opportunities</b>",
        ]
    )

    local_items = summary_data.get("local", [])
    if local_items:
        for item in local_items:
            title = escape_html(str(item.get("title", "")))
            summary = escape_html(str(item.get("summary", "")))
            url = escape_url(str(item.get("url", "")))
            lines.append(f'• <b>{title}</b> — {summary} (<a href="{url}">Details</a>)')
    else:
        lines.append("No new major local tech events detected today.")

    if reminders:
        lines.extend(["", "⏰ <b>Deadlines Coming Up</b>"])
        for rem in reminders:
            r_title = escape_html(str(rem.get("title", "")))
            r_date = escape_html(str(rem.get("deadline", "")))
            days_left = int(rem.get("days_left", 0))
            day_word = "day" if days_left == 1 else "days"
            r_url = escape_url(str(rem.get("url", "")))
            lines.append(
                f'• <b>{r_title}</b> — closes {r_date} ({days_left} {day_word} left) '
                f'(<a href="{r_url}">Open</a>)'
            )

    return "\n".join(lines)


def format_feedback_message_and_keyboard(
    summary_data: dict[str, list[dict[str, Any]]],
) -> tuple[str, dict[str, Any]] | None:
    """Build the 'Rate today's picks' message and inline keyboard (up/dn/sv)."""
    ordered_items = list(summary_data.get("tech", [])) + list(summary_data.get("local", []))
    if not ordered_items:
        return None

    lines = ["<b>Rate today's picks</b>"]
    keyboard_rows: list[list[dict[str, str]]] = []

    for idx, item in enumerate(ordered_items, start=1):
        item_id = str(item.get("id", "")).strip()
        if not item_id:
            continue
        short_title = str(item.get("title", "")).strip()
        if len(short_title) > 55:
            short_title = short_title[:52].rstrip() + "..."
        lines.append(f"{idx}. {escape_html(short_title)}")
        keyboard_rows.append(
            [
                {"text": f"👍 {idx}", "callback_data": f"up:{item_id}"},
                {"text": f"👎 {idx}", "callback_data": f"dn:{item_id}"},
                {"text": f"💾 {idx}", "callback_data": f"sv:{item_id}"},
            ]
        )

    if not keyboard_rows:
        return None

    return "\n".join(lines), {"inline_keyboard": keyboard_rows}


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


def answer_callback_query(
    callback_query_id: str,
    text: str = "",
    show_alert: bool = False,
    timeout: int = 8,
) -> bool:
    """Acknowledge a Telegram inline keyboard callback_query to stop the spinner."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not callback_query_id:
        return False

    api_url = f"https://api.telegram.org/bot{token}/answerCallbackQuery"
    payload: dict[str, Any] = {
        "callback_query_id": callback_query_id,
        "text": text,
        "show_alert": show_alert,
    }
    try:
        resp = requests.post(api_url, json=payload, timeout=timeout)
        return resp.status_code == 200
    except Exception:
        return False
