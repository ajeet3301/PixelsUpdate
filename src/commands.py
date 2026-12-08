from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.fetchers import (
    enrich_og_descriptions,
    fetch_local_news,
    fetch_shared_sources,
    filter_hackathons_for_place,
)
from src.ranking import prepare_candidates
from src.state import (
    MAX_INTEREST_LENGTH,
    MAX_INTERESTS_COUNT,
    MAX_NAME_LENGTH,
    get_max_users,
    get_system_status,
    get_user,
    merge_and_save_user,
    prune_seen,
    record_source_health_batch,
    register_user,
)
from src.summarizer import summarize_briefing
from src.telegram_sender import (
    MAIN_REPLY_KEYBOARD,
    TODAY_BUTTON_TEXT,
    escape_html,
    format_briefing_message,
    send_telegram_message,
)
from src.weather import fetch_weather_and_aqi, geocode_place

CACHE_TTL_SECONDS = 6 * 3600


def is_recent_cached_brief(
    user: dict[str, Any],
    now_epoch: int | None = None,
    ttl_seconds: int = CACHE_TTL_SECONDS,
) -> bool:
    """Return True if user already received a briefing within the last 6 hours."""
    lb = user.get("last_brief")
    if not isinstance(lb, dict) or not lb.get("html") or not lb.get("ts"):
        return False
    now = int(time.time()) if now_epoch is None else int(now_epoch)
    return (now - int(lb["ts"])) < ttl_seconds


def build_user_briefing(
    user: dict[str, Any],
    shared_data: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], list[str], dict[str, bool]]:
    """Build a personalised briefing for one user."""
    shared = shared_data if shared_data is not None else fetch_shared_sources(timeout=8)
    place = str(user.get("place", "New Delhi"))
    interests = list(user.get("interests") or ["tech", "AI", "hackathons", "internships"])
    lat = float(user.get("lat", 28.6139))
    lon = float(user.get("lon", 77.2090))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_local = pool.submit(fetch_local_news, place, interests, 8)
        f_weather = pool.submit(fetch_weather_and_aqi, lat, lon, 8)
        local_news, local_ok = f_local.result()
        weather = f_weather.result()

    hackathons = filter_hackathons_for_place(shared.get("hackathons", []), place)
    candidates = prepare_candidates(shared.get("tech", []), hackathons + local_news, user)
    enrich_og_descriptions(candidates.get("tech", []), max_items=10, timeout=3)

    summary_data, groq_status = summarize_briefing(candidates, user)
    html_msg = format_briefing_message(summary_data, user, weather=weather)

    by_id = {
        item["id"]: item["seen_key"]
        for bucket in ("tech", "local")
        for item in candidates.get(bucket, [])
        if item.get("id") and item.get("seen_key")
    }
    used_keys = [
        by_id[item["id"]]
        for bucket in ("tech", "local")
        for item in summary_data.get(bucket, [])
        if item.get("id") in by_id
    ]
    combined_status = {**shared.get("source_status", {}), "google_news_local": local_ok}
    return html_msg, groq_status, used_keys, combined_status


def _format_profile_html(user: dict[str, Any]) -> str:
    return (
        "<b>Your Morning Briefing Profile</b>\n"
        f"• <b>Name:</b> {escape_html(str(user.get('name', '')))}\n"
        f"• <b>Place:</b> {escape_html(str(user.get('place', '')))}\n"
        f"• <b>Interests:</b> {escape_html(', '.join(user.get('interests', [])))}\n"
        f"• <b>Tone:</b> {escape_html(str(user.get('tone', 'concise')))}\n"
        f"• <b>Mode:</b> {escape_html(str(user.get('mode', 'both')))}\n"
        f"• <b>Paused:</b> {'Yes' if user.get('paused') else 'No'}"
    )


def _handle_today_request(chat_id: str, user: dict[str, Any]) -> None:
    if is_recent_cached_brief(user):
        send_telegram_message(
            chat_id,
            user["last_brief"]["html"],
            reply_markup=MAIN_REPLY_KEYBOARD,
        )
        return

    send_telegram_message(
        chat_id,
        "Fetching your update…",
        parse_mode=None,
        reply_markup=MAIN_REPLY_KEYBOARD,
    )
    html_msg, groq_status, used_keys, src_status = build_user_briefing(user)
    sent = send_telegram_message(chat_id, html_msg, reply_markup=MAIN_REPLY_KEYBOARD)
    if sent:
        now = int(time.time())
        new_seen = prune_seen(user.get("seen"), now_epoch=now)
        for skey in used_keys:
            new_seen[skey] = now
        merge_and_save_user(
            chat_id,
            {
                "seen": new_seen,
                "last_brief": {"ts": now, "html": html_msg},
            },
        )
    record_source_health_batch(src_status, groq_status)


def handle_message(message: dict[str, Any]) -> None:
    """Process a single incoming private Telegram message update."""
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return

    chat_id = str(chat.get("id", "")).strip()
    text = str(message.get("text") or "").strip()
    if not chat_id or not text:
        return

    # 1. /start (with optional INVITE_CODE)
    if text.lower().startswith("/start"):
        parts = text.split(maxsplit=1)
        code = parts[1].strip() if len(parts) > 1 else ""
        invite_required = os.getenv("INVITE_CODE", "").strip()

        existing = get_user(chat_id)
        if existing is not None:
            send_telegram_message(
                chat_id,
                f"👋 Welcome back, <b>{escape_html(existing['name'])}</b>!\n\n"
                f"{_format_profile_html(existing)}\n\n"
                "Commands: /today, /profile, /name, /place, /interests, /tone, /mode, /pause, /resume, /status",
                reply_markup=MAIN_REPLY_KEYBOARD,
            )
            return

        if invite_required and code != invite_required:
            send_telegram_message(
                chat_id,
                "This bot requires an invite code. Use /start <INVITE_CODE>.",
                parse_mode=None,
            )
            return

        new_user, status = register_user(chat_id)
        if status == "max_users_reached":
            send_telegram_message(
                chat_id,
                f"Sorry, this bot has reached its maximum capacity ({get_max_users()} users).",
                parse_mode=None,
            )
            return
        if not new_user:
            send_telegram_message(
                chat_id,
                "Could not register right now (state store unavailable). Please try again later.",
                parse_mode=None,
            )
            return

        send_telegram_message(
            chat_id,
            "👋 Welcome! Let's set up your morning briefing.\nWhat is your <b>name</b>?",
            reply_markup=MAIN_REPLY_KEYBOARD,
        )
        return

    # 2. Ignore unregistered users
    user = get_user(chat_id)
    if user is None:
        return

    # 3. Persistent reply-keyboard button
    if text == TODAY_BUTTON_TEXT:
        _handle_today_request(chat_id, user)
        return

    # 4. Step-by-step onboarding
    pending = user.get("pending_step")
    if pending and not text.startswith("/"):
        if pending == "name":
            clean_name = text.strip()[:MAX_NAME_LENGTH]
            merge_and_save_user(chat_id, {"name": clean_name, "pending_step": "place", "last_brief": None})
            send_telegram_message(
                chat_id,
                f"Nice to meet you, <b>{escape_html(clean_name)}</b>! Which city/place are you in? (e.g. Pune, Delhi, Bengaluru)",
            )
            return
        if pending == "place":
            geo = geocode_place(text)
            if not geo:
                send_telegram_message(
                    chat_id,
                    "Couldn't find that place. Please enter a valid city name (e.g. Pune, Delhi, Bengaluru):",
                    parse_mode=None,
                )
                return
            lat, lon, resolved = geo
            merge_and_save_user(
                chat_id,
                {"place": resolved, "lat": lat, "lon": lon, "pending_step": "interests", "last_brief": None},
            )
            send_telegram_message(
                chat_id,
                f"📍 Place set to <b>{escape_html(resolved)}</b>.\nWhat are your tech interests? (comma-separated, e.g. AI, hackathons, internships)",
            )
            return
        if pending == "interests":
            interests = [
                x.strip()[:MAX_INTEREST_LENGTH]
                for x in text.split(",")
                if x.strip()
            ][:MAX_INTERESTS_COUNT]
            updated, _ = merge_and_save_user(
                chat_id,
                {"interests": interests or user["interests"], "pending_step": None, "last_brief": None},
            )
            send_telegram_message(
                chat_id,
                f"✅ All set!\n\n{_format_profile_html(updated)}\n\nTap <b>{escape_html(TODAY_BUTTON_TEXT)}</b> anytime!",
                reply_markup=MAIN_REPLY_KEYBOARD,
            )
            return

    if not text.startswith("/"):
        return

    parts = text.split(maxsplit=1)
    cmd = parts[0].split("@")[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/profile":
        send_telegram_message(chat_id, _format_profile_html(user), reply_markup=MAIN_REPLY_KEYBOARD)
        return

    if cmd == "/name":
        if not arg:
            send_telegram_message(chat_id, "Usage: /name <your name>")
            return
        updated, _ = merge_and_save_user(
            chat_id, {"name": arg[:MAX_NAME_LENGTH], "pending_step": None, "last_brief": None}
        )
        send_telegram_message(chat_id, f"✅ Name updated to <b>{escape_html(updated['name'])}</b>.")
        return

    if cmd == "/place":
        if not arg:
            send_telegram_message(chat_id, "Usage: /place <city or area>")
            return
        geo = geocode_place(arg)
        if not geo:
            send_telegram_message(
                chat_id,
                "Couldn't find that place. Please try a clearer city name (e.g. /place Pune).",
                parse_mode=None,
            )
            return
        lat, lon, resolved = geo
        updated, _ = merge_and_save_user(
            chat_id,
            {"place": resolved, "lat": lat, "lon": lon, "pending_step": None, "last_brief": None},
        )
        send_telegram_message(
            chat_id,
            f"✅ Place updated to <b>{escape_html(updated['place'])}</b> ({lat:.2f}, {lon:.2f}).",
        )
        return

    if cmd == "/interests":
        items = [
            x.strip()[:MAX_INTEREST_LENGTH]
            for x in arg.split(",")
            if x.strip()
        ][:MAX_INTERESTS_COUNT]
        if not items:
            send_telegram_message(chat_id, "Usage: /interests AI, web3, internships, hackathons")
            return
        updated, _ = merge_and_save_user(
            chat_id, {"interests": items, "pending_step": None, "last_brief": None}
        )
        send_telegram_message(
            chat_id,
            f"✅ Interests updated: {escape_html(', '.join(updated['interests']))}",
        )
        return

    if cmd == "/tone":
        tone = arg.lower()
        if tone not in ("concise", "detailed"):
            send_telegram_message(chat_id, "Usage: /tone concise OR /tone detailed")
            return
        updated, _ = merge_and_save_user(chat_id, {"tone": tone, "last_brief": None})
        send_telegram_message(chat_id, f"✅ Tone set to <b>{escape_html(updated['tone'])}</b>.")
        return

    if cmd == "/mode":
        mode = arg.lower()
        if mode not in ("morning", "ondemand", "both"):
            send_telegram_message(chat_id, "Usage: /mode morning | ondemand | both")
            return
        updated, _ = merge_and_save_user(chat_id, {"mode": mode, "last_brief": None})
        send_telegram_message(chat_id, f"✅ Mode set to <b>{escape_html(updated['mode'])}</b>.")
        return

    if cmd == "/pause":
        merge_and_save_user(chat_id, {"paused": True})
        send_telegram_message(chat_id, "⏸️ Daily morning briefing paused.")
        return

    if cmd == "/resume":
        merge_and_save_user(chat_id, {"paused": False})
        send_telegram_message(chat_id, "▶️ Daily morning briefing resumed.")
        return

    if cmd == "/today":
        _handle_today_request(chat_id, user)
        return

    if cmd == "/status":
        status = get_system_status()
        health = status.get("health") or {}
        groq = status.get("groq") or {}
        lines = [f"<b>System Status</b> (Gist: {'✅' if status.get('gist_ok') else '⚠️'})"]
        if health:
            for src, info in health.items():
                fails = int(info.get("consecutive_failures") or 0)
                last_ok = escape_html(str(info.get("last_ok") or "never"))
                icon = "✅" if fails == 0 else "⚠️"
                lines.append(f"{icon} <b>{escape_html(src)}</b>: last ok {last_ok}, streak {fails}")
        else:
            lines.append("No source health recorded yet.")
        lines.append(
            f"\n<b>Groq</b>: model={escape_html(str(groq.get('model', 'unknown')))}, "
            f"fallback={groq.get('fallback')}"
        )
        send_telegram_message(chat_id, "\n".join(lines), reply_markup=MAIN_REPLY_KEYBOARD)
        return

    send_telegram_message(
        chat_id,
        "Unknown command. Try /today, /profile, /name, /place, /interests, /tone, /mode, /pause, /resume, or /status.",
        reply_markup=MAIN_REPLY_KEYBOARD,
    )
