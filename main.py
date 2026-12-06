from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import os
import sys
import time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from src.commands import build_user_briefing, handle_message
from src.fetchers import fetch_shared_sources
from src.state import (
    get_default_user,
    get_system_status,
    list_registered_users,
    mark_daily_sent_ist,
    merge_and_save_user,
    prune_seen,
    record_source_health_batch,
)
from src.telegram_sender import (
    MAIN_REPLY_KEYBOARD,
    delete_webhook,
    get_updates,
    send_telegram_message,
)


def run_dry_run() -> int:
    """Print default user's briefing to stdout without Telegram or Gist."""
    user = get_default_user()
    html_msg, _, _, _ = build_user_briefing(user)
    print(html_msg)
    return 0


def _ist_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Asia/Kolkata"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def run_daily() -> int:
    """Send morning briefings to all active users whose mode is morning or both."""
    users, gist_ok = list_registered_users()
    if not users:
        print("No registered users and no fallback TELEGRAM_CHAT_ID.")
        return 0

    try:
        shared = fetch_shared_sources(timeout=8)
        src_status = shared.get("source_status", {})

        if src_status and not any(src_status.values()):
            for cid, user in users.items():
                if not user.get("paused") and user.get("mode") in ("morning", "both"):
                    send_telegram_message(
                        cid,
                        "Morning Briefing Alert: All shared news sources failed today.",
                        parse_mode=None,
                    )
            if gist_ok:
                record_source_health_batch(src_status)
            return 1

        last_groq = None
        all_status = dict(src_status)

        for cid, user in users.items():
            if user.get("paused") or user.get("mode") not in ("morning", "both"):
                continue
            html_msg, groq_status, used_keys, user_src_status = build_user_briefing(
                user, shared_data=shared
            )
            last_groq = groq_status
            all_status.update(user_src_status)

            sent = send_telegram_message(cid, html_msg, reply_markup=MAIN_REPLY_KEYBOARD)
            if sent and gist_ok:
                now = int(time.time())
                new_seen = prune_seen(user.get("seen"), now_epoch=now)
                for skey in used_keys:
                    new_seen[skey] = now
                merge_and_save_user(
                    cid,
                    {
                        "seen": new_seen,
                        "last_brief": {"ts": now, "html": html_msg},
                    },
                )

        if gist_ok:
            mark_daily_sent_ist(_ist_now().date().isoformat())
            alerts = record_source_health_batch(all_status, last_groq)
            for failed_src in alerts:
                owner_cid = os.getenv("TELEGRAM_CHAT_ID", "").strip() or next(iter(users))
                send_telegram_message(
                    owner_cid,
                    f"Source {failed_src} has failed 3 days in a row.",
                    parse_mode=None,
                )

        return 0
    except Exception as exc:
        err_msg = f"Morning briefing failed: {type(exc).__name__}: {str(exc)[:200]}"
        owner_cid = os.getenv("TELEGRAM_CHAT_ID", "").strip() or next(iter(users), "")
        if owner_cid:
            send_telegram_message(owner_cid, err_msg, parse_mode=None)
        print(err_msg, file=sys.stderr)
        return 1


def run_listen(duration_seconds: int = 270) -> int:
    """Long-poll Telegram getUpdates for ~270s, with automatic morning catch-up."""
    delete_webhook()

    now_ist = _ist_now()
    if (now_ist.hour > 7 or (now_ist.hour == 7 and now_ist.minute >= 20)) and now_ist.hour < 12:
        status = get_system_status()
        today_str = now_ist.date().isoformat()
        if status.get("gist_ok") and status.get("last_daily_ist_date") != today_str:
            run_daily()

    deadline = time.monotonic() + duration_seconds
    offset: int | None = None

    while time.monotonic() < deadline:
        remaining = int(max(1, min(25, deadline - time.monotonic())))
        updates = get_updates(offset=offset, timeout=remaining)
        if not updates:
            continue

        max_uid = offset or 0
        for upd in updates:
            uid = int(upd.get("update_id") or 0)
            if uid >= max_uid:
                max_uid = uid + 1
            msg = upd.get("message") or upd.get("edited_message")
            if isinstance(msg, dict):
                try:
                    handle_message(msg)
                except Exception as exc:
                    print(f"Error handling update {uid}: {exc}", file=sys.stderr)

        offset = max_uid
        # Confirm processed batch to Telegram so updates are not re-delivered
        get_updates(offset=offset, timeout=0)

    return 0


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(description="PixelsUpdate Telegram Morning Briefing Bot")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Print default briefing to stdout.")
    group.add_argument("--daily", action="store_true", help="Send scheduled morning briefings.")
    group.add_argument("--listen", action="store_true", help="Poll Telegram getUpdates for 270s.")
    parser.add_argument(
        "--duration",
        type=int,
        default=270,
        help="Polling duration in seconds for --listen (default: 270).",
    )
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.dry_run:
        return run_dry_run()
    if args.daily:
        return run_daily()
    return run_listen(duration_seconds=args.duration)


if __name__ == "__main__":
    raise SystemExit(main())
