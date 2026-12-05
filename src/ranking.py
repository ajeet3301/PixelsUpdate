from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
import hashlib
import re
from typing import Any
from urllib.parse import urlparse

TOPIC_KEYWORDS = [
    "ai",
    "llm",
    "machine learning",
    "hackathon",
    "internship",
    "web3",
    "python",
    "cloud",
    "security",
    "open source",
    "startup",
    "developer",
]


def make_url_hash(url: str) -> str:
    """Return full SHA-1 hex digest of a normalized URL."""
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()


def make_item_id(url: str) -> str:
    """Return first 10 hex chars of SHA-1(url) so Telegram callback_data stays <64 bytes."""
    return make_url_hash(url)[:10]


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9\s]", "", title.lower()).strip()


def _normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    return f"{parsed.netloc.lower()}{parsed.path.rstrip('/')}".strip()


def _is_similar_title(title_a: str, title_b: str, threshold: float = 0.82) -> bool:
    norm_a = _normalize_title(title_a)
    norm_b = _normalize_title(title_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    return SequenceMatcher(None, norm_a, norm_b).ratio() >= threshold


def deduplicate_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove items with duplicate URLs or near-identical titles."""
    unique: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for item in items:
        url = str(item.get("url", "")).strip()
        title = str(item.get("title", "")).strip()
        if not url or not title:
            continue

        norm_url = _normalize_url(url)
        if norm_url in seen_urls:
            continue

        if any(_is_similar_title(title, str(existing["title"])) for existing in unique):
            continue

        seen_urls.add(norm_url)
        unique.append(item)

    return unique


def _parse_datetime(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def extract_tags(item: dict[str, Any], interests: list[str]) -> list[str]:
    """Tag an item with its source and matched interest/topic keywords."""
    text = f"{item.get('title', '')} {item.get('snippet', '')} {item.get('mode', '')}".lower()
    tags: list[str] = []

    source = str(item.get("source", "")).strip().lower()
    if source:
        tags.append(source.replace(" ", "_"))

    for kw in list(interests) + TOPIC_KEYWORDS:
        cleaned = kw.strip().lower()
        if not cleaned or cleaned in tags:
            continue
        pattern = rf"\b{re.escape(cleaned)}\b" if len(cleaned) <= 3 else re.escape(cleaned)
        if re.search(pattern, text):
            tags.append(cleaned)

    return tags[:8]


def score_item(
    item: dict[str, Any],
    profile: dict[str, Any],
    is_local: bool = False,
) -> float:
    """Compute a pre-LLM ranking score from recency, HN points, interests, weights, and deadlines."""
    score = 0.0
    now = datetime.now(timezone.utc)

    # Recency boost
    pub_dt = _parse_datetime(str(item.get("published", "")))
    if pub_dt:
        age_hours = max(0.0, (now - pub_dt).total_seconds() / 3600.0)
        if age_hours <= 24:
            score += 4.0
        elif age_hours <= 48:
            score += 2.5
        elif age_hours <= 168:
            score += 1.0

    # Hacker News engagement
    points = int(item.get("points") or 0)
    comments = int(item.get("comments") or 0)
    if points > 0:
        score += min(points / 40.0, 6.0)
    if comments > 0:
        score += min(comments / 50.0, 2.0)

    # Interest match
    interests = [i.strip().lower() for i in profile.get("interests", []) if i.strip()]
    tags = item.get("tags") or extract_tags(item, interests)
    for interest in interests:
        if interest in tags:
            score += 2.5

    # Learned user feedback weights
    weights = profile.get("weights") or {}
    if isinstance(weights, dict):
        for tag in tags:
            score += float(weights.get(tag, 0)) * 1.5

    # Upcoming deadline boost (especially for hackathons/local opportunities)
    deadline_str = item.get("deadline")
    if deadline_str:
        dl_dt = _parse_datetime(str(deadline_str))
        if dl_dt:
            days_left = (dl_dt.date() - now.date()).days
            if 0 <= days_left <= 7:
                score += 5.0 if is_local else 2.5
            elif 8 <= days_left <= 21:
                score += 3.0 if is_local else 1.5
            elif days_left > 21:
                score += 1.0

    return score


def prepare_candidates(
    raw_data: dict[str, list[dict[str, Any]]],
    profile: dict[str, Any],
    seen_hashes: set[str] | None = None,
    max_tech: int = 15,
    max_local: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """Deduplicate, filter seen items, tag, score, and select top ~25 items for Groq."""
    seen = seen_hashes or set()
    interests = list(profile.get("interests", ["tech", "AI", "hackathons", "internships"]))

    def _process_bucket(items: list[dict[str, Any]], is_local: bool, limit: int) -> list[dict[str, Any]]:
        deduped = deduplicate_items(items)
        filtered: list[dict[str, Any]] = []
        for item in deduped:
            url = str(item["url"]).strip()
            url_hash = make_url_hash(url)
            if url_hash in seen:
                continue
            enriched = dict(item)
            enriched["id"] = make_item_id(url)
            enriched["url_hash"] = url_hash
            enriched["tags"] = extract_tags(enriched, interests)
            enriched["_score"] = score_item(enriched, profile, is_local=is_local)
            filtered.append(enriched)

        filtered.sort(key=lambda x: x["_score"], reverse=True)
        return filtered[:limit]

    return {
        "tech": _process_bucket(raw_data.get("tech", []), is_local=False, limit=max_tech),
        "local": _process_bucket(raw_data.get("local", []), is_local=True, limit=max_local),
    }
