from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler
import json
import os
import sys
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from api.cron import run_briefing_pipeline  # noqa: E402
from src.profile_store import (  # noqa: E402
    add_saved_item,
    apply_feedback_weight,
    get_all_source_health,
    get_groq_status,
    get_item,
    get_last_brief_ids,
    get_profile,
    get_saved_items,
    remove_saved_item,
    update_profile,
)
from src.telegram_sender import (  # noqa: E402
    answer_callback_query,
    escape_html,
    escape_url,
    send_telegram_message,
)

TRACKED_SOURCES = [
    "google_news_tech",
    "hacker_news",
    "huggingface_papers",
    "google_news_local",
    "unstop",
    "devfolio",
]


def _is_valid_telegram_secret(header_value: str | None) -> bool:
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not expected or not header_value:
        return False
    return hmac.compare_digest(header_value.strip(), expected)


def _format_profile_html(profile: dict[str, Any]) -> str:
    name = escape_html(str(profile.get("name", "Ajeet")))
    interests = escape_html(", ".join(profile.get("interests", [])))
    location = escape_html(str(profile.get("location", "Greater Noida, Delhi NCR")))
    tone = escape_html(str(profile.get("tone", "concise")))
    paused = "Yes" if profile.get("paused") else "No"
    return (
        "<b>Your Morning Briefing Profile</b>\n"
        f"• <b>Name:</b> {name}\n"
        f"• <b>Interests:</b> {interests}\n"
        f"• <b>Location:</b> {location}\n"
        f"• <b>Tone:</b> {tone}\n"
        f"• <b>Paused:</b> {paused}"
    )


def _handle_callback_query(cq: dict[str, Any], allowed_chat_id: str) -> None:
    cq_id = str(cq.get("id", "")).strip()
    message = cq.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id", "")).strip()

    if not allowed_chat_id or chat_id != allowed_chat_id:
        if cq_id:
            answer_callback_query(cq_id, "Unauthorized", show_alert=False)
        return

    data = str(cq.get("data", "")).strip()
    action, _, item_id = data.partition(":")
    item = get_item(item_id)
    if not item:
        answer_callback_query(cq_id, "Item expired or not found")
        return

    if action == "up":
        apply_feedback_weight(chat_id, list(item.get("tags") or []), +1)
        answer_callback_query(cq_id, "👍 Liked! Will boost similar topics")
    elif action == "dn":
        apply_feedback_weight(chat_id, list(item.get("tags") or []), -1)
        answer_callback_query(cq_id, "👎 Noted! Will show less like this")
    elif action == "sv":
        _, status_msg = add_saved_item(chat_id, item_id, item)
        answer_callback_query(cq_id, status_msg)
    else:
        answer_callback_query(cq_id, "Unknown action")


def _handle_command(chat_id: str, text: str) -> None:
    parts = text.split(maxsplit=1)
    raw_cmd = parts[0].split("@")[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if raw_cmd == "/start":
        profile = get_profile(chat_id)
        reply = (
            f"👋 Hello {escape_html(profile['name'])}! Your daily morning briefing is ready.\n\n"
            f"{_format_profile_html(profile)}\n\n"
            "Commands:\n"
            "/setname &lt;name&gt;\n"
            "/interests &lt;a, b, c&gt;\n"
            "/location &lt;text&gt;\n"
            "/tone &lt;concise|detailed&gt;\n"
            "/pause | /resume\n"
            "/brief | /profile\n"
            "/save &lt;n&gt; | /saved | /unsave &lt;n&gt;\n"
            "/status"
        )
        send_telegram_message(chat_id, reply)
        return

    if raw_cmd == "/profile":
        send_telegram_message(chat_id, _format_profile_html(get_profile(chat_id)))
        return

    if raw_cmd == "/setname":
        if not arg:
            send_telegram_message(chat_id, "Usage: /setname &lt;name&gt;")
            return
        profile, _ = update_profile(chat_id, {"name": arg})
        send_telegram_message(chat_id, f"✅ Name updated to <b>{escape_html(profile['name'])}</b>.")
        return

    if raw_cmd == "/interests":
        items = [x.strip() for x in arg.split(",") if x.strip()]
        if not items:
            send_telegram_message(chat_id, "Usage: /interests AI, web3, internships, hackathons")
            return
        profile, _ = update_profile(chat_id, {"interests": items})
        send_telegram_message(
            chat_id,
            f"✅ Interests updated: {escape_html(', '.join(profile['interests']))}",
        )
        return

    if raw_cmd == "/location":
        if not arg:
            send_telegram_message(chat_id, "Usage: /location Greater Noida, Delhi NCR")
            return
        profile, _ = update_profile(chat_id, {"location": arg})
        send_telegram_message(
            chat_id,
            f"✅ Location updated to <b>{escape_html(profile['location'])}</b>.",
        )
        return

    if raw_cmd == "/tone":
        tone = arg.lower()
        if tone not in ("concise", "detailed"):
            send_telegram_message(chat_id, "Usage: /tone concise OR /tone detailed")
            return
        profile, _ = update_profile(chat_id, {"tone": tone})
        send_telegram_message(
            chat_id,
            f"✅ Summary tone set to <b>{escape_html(profile['tone'])}</b>.",
        )
        return

    if raw_cmd == "/pause":
        update_profile(chat_id, {"paused": True})
        send_telegram_message(chat_id, "⏸️ Daily morning briefing paused.")
        return

    if raw_cmd == "/resume":
        update_profile(chat_id, {"paused": False})
        send_telegram_message(chat_id, "▶️ Daily morning briefing resumed.")
        return

    if raw_cmd == "/brief":
        run_briefing_pipeline(chat_id, dry_run=False)
        return

    if raw_cmd == "/save":
        if not arg.isdigit():
            send_telegram_message(chat_id, "Usage: /save &lt;n&gt; (item number from last briefing)")
            return
        idx = int(arg)
        brief_ids = get_last_brief_ids(chat_id)
        if idx < 1 or idx > len(brief_ids):
            send_telegram_message(chat_id, f"Invalid item number. Choose 1..{len(brief_ids)}.")
            return
        item_id = brief_ids[idx - 1]
        item = get_item(item_id)
        if not item:
            send_telegram_message(chat_id, "That item has expired from cache.")
            return
        _, msg = add_saved_item(chat_id, item_id, item)
        send_telegram_message(chat_id, f"{escape_html(msg)} — <b>{escape_html(item['title'])}</b>")
        return

    if raw_cmd == "/saved":
        saved = get_saved_items(chat_id)
        if not saved:
            send_telegram_message(chat_id, "No saved items yet. Tap 💾 on a briefing or use /save &lt;n&gt;.")
            return
        lines = ["<b>Saved Items &amp; Deadlines</b>"]
        for i, entry in enumerate(saved, start=1):
            title = escape_html(str(entry.get("title", "")))
            dl = escape_html(str(entry.get("deadline") or "No deadline"))
            url = escape_url(str(entry.get("url", "")))
            lines.append(f'{i}. <b>{title}</b> — {dl} (<a href="{url}">Open</a>)')
        send_telegram_message(chat_id, "\n".join(lines))
        return

    if raw_cmd == "/unsave":
        if not arg.isdigit():
            send_telegram_message(chat_id, "Usage: /unsave &lt;n&gt;")
            return
        removed = remove_saved_item(chat_id, int(arg))
        if not removed:
            send_telegram_message(chat_id, "Invalid saved item number.")
            return
        send_telegram_message(chat_id, f"🗑️ Removed: <b>{escape_html(str(removed.get('title', '')))}</b>")
        return

    if raw_cmd == "/status":
        health_map = get_all_source_health(TRACKED_SOURCES)
        groq = get_groq_status()
        lines = ["<b>Source Health &amp; Groq Status</b>"]
        for src in TRACKED_SOURCES:
            info = health_map.get(src, {})
            last_ok = escape_html(str(info.get("last_ok") or "never"))
            fails = int(info.get("consecutive_failures") or 0)
            icon = "✅" if fails == 0 else "⚠️"
            lines.append(f"{icon} <b>{escape_html(src)}</b>: last ok {last_ok}, streak {fails} failures")
        g_ok = "✅" if groq.get("ok") else ("⚠️" if groq.get("ok") is False else "ℹ️")
        lines.append(
            f"\n{g_ok} <b>Groq</b>: model={escape_html(str(groq.get('model', 'unknown')))}, "
            f"fallback={groq.get('fallback')}"
        )
        send_telegram_message(chat_id, "\n".join(lines))
        return

    send_telegram_message(
        chat_id,
        "Unknown command. Try /brief, /profile, /saved, /status, /setname, /interests, /location, /tone, /pause, or /resume.",
    )


class handler(BaseHTTPRequestHandler):
    """Vercel Python serverless handler for Telegram webhook updates."""

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if not _is_valid_telegram_secret(self.headers.get("X-Telegram-Bot-Api-Secret-Token")):
            self._send_json(403, {"error": "Forbidden"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0

        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            update = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._send_json(400, {"error": "Invalid JSON"})
            return

        allowed_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

        if "callback_query" in update and isinstance(update["callback_query"], dict):
            _handle_callback_query(update["callback_query"], allowed_chat_id)
            self._send_json(200, {"ok": True})
            return

        message = update.get("message") or update.get("edited_message") or {}
        chat_id = str((message.get("chat") or {}).get("id", "")).strip()
        text = str(message.get("text", "")).strip()

        if not allowed_chat_id or chat_id != allowed_chat_id:
            self._send_json(200, {"ok": True, "ignored": True})
            return

        if text.startswith("/"):
            _handle_command(chat_id, text)

        self._send_json(200, {"ok": True})

    def log_message(self, format: str, *args: object) -> None:
        return
