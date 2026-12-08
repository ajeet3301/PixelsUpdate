from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.commands import is_recent_cached_brief
from src.fetchers import filter_hackathons_for_place
from src.ranking import deduplicate_items, score_item
from src.state import count_users, merge_user_state, prune_seen
from src.summarizer import _reattach_urls
from src.telegram_sender import (
    format_briefing_message,
    get_ist_greeting,
    split_message,
)
from src.weather import aqi_label_and_tip


def test_prune_seen_drops_expired_entries() -> None:
    now = 1_800_000_000
    seen_in = {
        "fresh": now - 100,
        "exact_boundary": now - (14 * 86400),
        "expired": now - (14 * 86400 + 1),
    }
    pruned = prune_seen(seen_in, now_epoch=now)
    assert "fresh" in pruned
    assert "exact_boundary" in pruned
    assert "expired" not in pruned


def test_merge_user_state_preserves_other_users_and_meta() -> None:
    state = {
        "111": {"name": "Alice", "place": "Pune"},
        "222": {"name": "Bob", "place": "Mumbai", "tone": "concise"},
        "_meta": {"health": {"hn": {"consecutive_failures": 0}}},
    }
    merged = merge_user_state(state, "222", {"place": "Delhi", "tone": "detailed"})
    assert merged["111"]["name"] == "Alice"
    assert merged["222"]["place"] == "Delhi"
    assert merged["222"]["tone"] == "detailed"
    assert "_meta" in merged
    assert count_users(merged) == 2


def test_split_message_and_html_escaping() -> None:
    user = {"name": "Test <User> & Co", "place": "Pune"}
    weather = {
        "temp_max": 31,
        "temp_min": 18,
        "rain_prob": 60,
        "aqi": 180,
        "aqi_label": "Unhealthy",
        "tip": "carry a mask outdoors",
    }
    many = [
        {
            "title": f"Headline {i} <tag> & ampersand",
            "summary": "X " * 450,
            "url": f'https://example.com/{i}?q="a"&b=1',
        }
        for i in range(5)
    ]
    msg = format_briefing_message({"tech": many, "local": []}, user, weather=weather)
    assert "&lt;User&gt; &amp; Co" in msg
    assert "High 31°C / Low 18°C" in msg
    assert "US AQI 180 (Unhealthy)" in msg
    assert "carry an umbrella" in msg
    assert "%22a%22" in msg
    assert len(msg) > 4096

    chunks = split_message(msg, 4096)
    assert len(chunks) >= 2
    assert all(len(c) <= 4096 for c in chunks)
    assert all(c.startswith("☀️") or c.startswith("• ") for c in chunks)


def test_deduplicate_items_by_url_and_title() -> None:
    items = [
        {"title": "OpenAI launches new model", "url": "https://example.com/news/1"},
        {"title": "OpenAI launches new model!", "url": "https://other.com/news/2"},
        {"title": "Different headline", "url": "https://example.com/news/1/"},
        {"title": "Rust 2.0 announced", "url": "https://rust-lang.org/post"},
    ]
    deduped = deduplicate_items(items)
    assert len(deduped) == 2
    assert deduped[0]["title"] == "OpenAI launches new model"
    assert deduped[1]["title"] == "Rust 2.0 announced"


def test_score_item_uses_word_boundaries() -> None:
    # "said" contains "ai", "against" contains "ai", "spaceship" contains "space"/"chip"
    non_ai = {
        "title": "Minister said something against spaceship policy",
        "snippet": "General political news",
        "source": "Google News Tech",
    }
    real_ai = {
        "title": "New AI model achieves breakthrough",
        "snippet": "Open-source research paper",
        "source": "Hugging Face Papers",
        "upvotes": 30,
    }
    s_non_ai = score_item(non_ai, ["AI"])
    s_real_ai = score_item(real_ai, ["AI"])
    assert s_non_ai == 0.0
    assert s_real_ai > 10.0


def test_filter_hackathons_whole_word_city_only() -> None:
    hackathons = [
        {"title": "Incredible Hack 2026", "mode": "offline", "city": "Mumbai"},
        {"title": "NCR Builders", "mode": "offline", "city": "Bengaluru, Karnataka"},
        {"title": "Global Online Hack", "mode": "online", "city": ""},
        {"title": "Surat Fest", "mode": "hybrid", "city": "Surat"},
    ]
    kept = filter_hackathons_for_place(hackathons, "Bengaluru")
    titles = {h["title"] for h in kept}
    assert "Incredible Hack 2026" not in titles
    assert "Surat Fest" not in titles
    assert "NCR Builders" in titles
    assert "Global Online Hack" in titles


def test_reattach_urls_prevents_invented_urls() -> None:
    candidates = {
        "tech": [{"id": "abc1234567", "title": "Real Title", "url": "https://real.example.com"}],
        "local": [],
    }
    parsed = {
        "tech": [
            {"id": "abc1234567", "title": "Short Title", "summary": "Concise summary."},
            {"id": "invented99", "title": "Fake", "summary": "Should be dropped."},
        ],
        "local": [],
    }
    out = _reattach_urls(parsed, candidates)
    assert len(out["tech"]) == 1
    assert out["tech"][0]["url"] == "https://real.example.com"


def test_aqi_label_and_tip_us_epa_scale() -> None:
    assert aqi_label_and_tip(35)[0] == "Good"
    assert aqi_label_and_tip(80)[0] == "Moderate"
    assert aqi_label_and_tip(130)[0] == "Unhealthy for Sensitive Groups"
    assert aqi_label_and_tip(180)[0] == "Unhealthy"
    assert aqi_label_and_tip(250)[0] == "Very Unhealthy"
    assert aqi_label_and_tip(350)[0] == "Hazardous"


def test_is_recent_cached_brief() -> None:
    now = 1_800_000_000
    assert is_recent_cached_brief({"last_brief": {"ts": now - 3600, "html": "hi"}}, now_epoch=now)
    assert not is_recent_cached_brief(
        {"last_brief": {"ts": now - (6 * 3600 + 1), "html": "hi"}}, now_epoch=now
    )


def test_time_aware_greeting() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    assert get_ist_greeting(datetime(2026, 12, 8, 7, 30, tzinfo=ist)) == "Good morning"
    assert get_ist_greeting(datetime(2026, 12, 8, 14, 0, tzinfo=ist)) == "Good afternoon"
    assert get_ist_greeting(datetime(2026, 12, 8, 18, 30, tzinfo=ist)) == "Good evening"
    assert get_ist_greeting(datetime(2026, 12, 8, 23, 0, tzinfo=ist)) == "Hello"
