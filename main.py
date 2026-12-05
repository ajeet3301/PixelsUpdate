from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import sys

from dotenv import load_dotenv

from api.cron import handler, run_briefing_pipeline  # noqa: F401
from src.fetchers import fetch_all_sources
from src.profile_store import get_default_profile
from src.ranking import prepare_candidates
from src.summarizer import summarize_briefing
from src.telegram_sender import format_briefing_message
from src.weather import fetch_weather_and_aqi


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Daily Telegram Morning Briefing Bot (local runner)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch, rank, summarize, and print the briefing to stdout without Redis or Telegram.",
    )
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.dry_run:
        profile = get_default_profile()
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_sources = pool.submit(fetch_all_sources, profile, 8)
            f_weather = pool.submit(fetch_weather_and_aqi, 8)
            raw_data = f_sources.result()
            weather = f_weather.result()

        candidates = prepare_candidates(raw_data, profile)
        summary_data, _ = summarize_briefing(candidates, profile)
        message = format_briefing_message(summary_data, profile, weather=weather)
        print(message)
        return 0

    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not chat_id:
        print("Error: TELEGRAM_CHAT_ID is not set.", file=sys.stderr)
        return 1

    result = run_briefing_pipeline(chat_id, dry_run=False)
    print(f"Pipeline result: {result['status']}")
    return 0 if result["status"] in ("sent", "paused") else 1


if __name__ == "__main__":
    raise SystemExit(main())
