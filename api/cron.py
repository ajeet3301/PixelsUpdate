from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hmac
from http.server import BaseHTTPRequestHandler
import json
import os
import sys
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from src.fetchers import fetch_all_sources  # noqa: E402
from src.profile_store import (  # noqa: E402
    get_profile,
    get_seen_hashes,
    mark_seen,
    mark_source_alerted,
    process_deadline_reminders,
    record_groq_status,
    record_source_health,
    save_last_brief_ids,
    save_sent_items,
)
from src.ranking import make_url_hash, prepare_candidates  # noqa: E402
from src.summarizer import summarize_briefing  # noqa: E402
from src.telegram_sender import (  # noqa: E402
    format_briefing_message,
    format_feedback_message_and_keyboard,
    get_ist_today,
    send_telegram_message,
)
from src.weather import fetch_weather_and_aqi  # noqa: E402


def _is_authorized(auth_header: str | None) -> bool:
    secret = os.getenv("CRON_SECRET", "").strip()
    if not secret or not auth_header:
        return False
    expected = f"Bearer {secret}"
    return hmac.compare_digest(auth_header.strip(), expected)


def run_briefing_pipeline(chat_id: str, dry_run: bool = False) -> dict[str, Any]:
    """Execute the full briefing pipeline and return result metadata + formatted message."""
    profile = get_profile(chat_id)
    if not dry_run and profile.get("paused", False):
        return {"status": "paused", "sent": False, "message": ""}

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_sources = pool.submit(fetch_all_sources, profile, 8)
        f_weather = pool.submit(fetch_weather_and_aqi, 8)
        raw_data = f_sources.result()
        weather = f_weather.result()

    source_status: dict[str, bool] = raw_data.get("source_status", {})
    if not dry_run:
        for src, ok in source_status.items():
            health = record_source_health(src, ok)
            if (
                not ok
                and int(health.get("consecutive_failures") or 0) >= 3
                and not health.get("alerted")
            ):
                if chat_id:
                    send_telegram_message(
                        chat_id,
                        f"Source {src} has failed 3 days in a row.",
                        parse_mode=None,
                    )
                mark_source_alerted(src, health)

    if source_status and not any(source_status.values()):
        if not dry_run and chat_id:
            send_telegram_message(
                chat_id,
                "Morning Briefing Alert: All news sources failed today.",
                parse_mode=None,
            )
        return {
            "status": "all_sources_failed",
            "sent": False,
            "message": "Morning Briefing Alert: All news sources failed today.",
        }

    all_hashes = [
        make_url_hash(str(item["url"]))
        for bucket in ("tech", "local")
        for item in raw_data.get(bucket, [])
        if item.get("url")
    ]
    seen_hashes = get_seen_hashes(chat_id, all_hashes) if chat_id else set()
    candidates = prepare_candidates(raw_data, profile, seen_hashes=seen_hashes)

    summary_data, groq_status = summarize_briefing(candidates, profile)
    if not dry_run:
        record_groq_status(groq_status)
        if groq_status.get("fallback") and chat_id:
            err_note = groq_status.get("error") or "unknown error"
            send_telegram_message(
                chat_id,
                f"Notice: Groq summarisation fell back to raw links ({err_note}).",
                parse_mode=None,
            )

    reminders = process_deadline_reminders(chat_id, get_ist_today(), dry_run=dry_run)
    message = format_briefing_message(
        summary_data,
        profile,
        weather=weather,
        reminders=reminders,
    )

    if dry_run:
        return {"status": "dry_run", "sent": False, "message": message}

    if not chat_id:
        return {"status": "missing_chat_id", "sent": False, "message": message}

    sent = send_telegram_message(chat_id, message)
    if sent:
        ordered_items = list(summary_data.get("tech", [])) + list(summary_data.get("local", []))
        sent_hashes = [make_url_hash(str(x["url"])) for x in ordered_items if x.get("url")]
        mark_seen(chat_id, sent_hashes)
        save_sent_items(ordered_items)
        save_last_brief_ids(chat_id, [str(x["id"]) for x in ordered_items if x.get("id")])

        fb = format_feedback_message_and_keyboard(summary_data)
        if fb:
            fb_text, fb_markup = fb
            send_telegram_message(chat_id, fb_text, reply_markup=fb_markup)

    return {"status": "sent" if sent else "failed", "sent": sent, "message": message}


class handler(BaseHTTPRequestHandler):
    """Vercel Python serverless handler for daily cron and dry-run briefing."""

    def _send_response(self, status: int, body: str, content_type: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if not _is_authorized(self.headers.get("Authorization")):
            self._send_response(
                401,
                json.dumps({"error": "Unauthorized"}),
                "application/json; charset=utf-8",
            )
            return

        query = parse_qs(urlparse(self.path).query)
        dry_run = query.get("dry_run", ["0"])[0] == "1"
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

        try:
            result = run_briefing_pipeline(chat_id, dry_run=dry_run)
            if dry_run:
                self._send_response(200, result["message"], "text/plain; charset=utf-8")
                return

            status_code = 200 if result["status"] in ("sent", "paused", "all_sources_failed") else 502
            self._send_response(
                status_code,
                json.dumps({"status": result["status"], "sent": result["sent"]}),
                "application/json; charset=utf-8",
            )
        except Exception as exc:
            if not dry_run and chat_id:
                send_telegram_message(
                    chat_id,
                    f"Morning briefing failed: {type(exc).__name__}: {str(exc)[:200]}",
                    parse_mode=None,
                )
            self._send_response(
                500,
                json.dumps({"error": type(exc).__name__, "detail": str(exc)[:200]}),
                "application/json; charset=utf-8",
            )

    def do_POST(self) -> None:
        if urlparse(self.path).path.rstrip("/") == "/api/webhook":
            from api.webhook import handle_webhook_post

            handle_webhook_post(self)
            return
        self._send_response(405, json.dumps({"error": "Method Not Allowed"}), "application/json")

    def log_message(self, format: str, *args: object) -> None:
        return
