from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
import hashlib
import re
from typing import Any
from urllib.parse import urlparse

HIGH_SIGNAL_KEYWORDS = (
    "ai",
    "llm",
    "model",
    "paper",
    "research",
    "benchmark",
    "open-source",
    "open source",
    "agent",
    "reasoning",
    "quantum",
    "chip",
    "gpu",
    "robot",
    "security",
    "linux",
    "kernel",
    "breakthrough",
    "fusion",
    "space",
    "biotech",
)

LOW_SIGNAL_KEYWORDS = (
    "camera",
    "megapixel",
    "smartphone",
    "unboxing",
    "review",
    "leak",
    "rumor",
    "hints",
    "wallpaper",
)


def make_seen_key(url: str) -> str:
    """Return first 12 hex chars of SHA-1(url) for seen-memory storage."""
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:12]


def make_item_id(url: str) -> str:
    """Return first 10 hex chars of SHA-1(url) for LLM ID referencing."""
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:10]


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


def score_item(
    item: dict[str, Any],
    interests: list[str],
    is_local: bool = False,
) -> float:
    """Pre-rank by recency, research/HN signal, interest match, and deadlines."""
    score = 0.0
    now = datetime.now(timezone.utc)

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
    if points > 0:
        score += min(points / 40.0, 7.0)

    # Hugging Face Daily Papers research boost
    if item.get("source") == "Hugging Face Papers":
        upvotes = int(item.get("upvotes") or 0)
        score += 5.5 + min(upvotes / 15.0, 4.0)

    text = f"{item.get('title', '')} {item.get('snippet', '')}".lower()
    for kw in interests:
        cleaned = kw.strip().lower()
        if not cleaned:
            continue
        pattern = rf"\b{re.escape(cleaned)}\b" if len(cleaned) <= 3 else re.escape(cleaned)
        if re.search(pattern, text):
            score += 2.5

    for kw in HIGH_SIGNAL_KEYWORDS:
        if kw in text:
            score += 1.2

    for kw in LOW_SIGNAL_KEYWORDS:
        if kw in text:
            score -= 3.5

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
    tech_items: list[dict[str, Any]],
    local_items: list[dict[str, Any]],
    user: dict[str, Any],
    max_tech: int = 20,
    max_local: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """Deduplicate, drop seen items, score, and select top ~25 items for Groq."""
    seen_map = user.get("seen") or {}
    interests = list(user.get("interests") or ["tech", "AI", "hackathons", "internships"])

    def _process(items: list[dict[str, Any]], is_local: bool, limit: int) -> list[dict[str, Any]]:
        deduped = deduplicate_items(items)
        filtered: list[dict[str, Any]] = []
        for item in deduped:
            url = str(item["url"]).strip()
            skey = make_seen_key(url)
            if skey in seen_map:
                continue
            enriched = dict(item)
            enriched["id"] = make_item_id(url)
            enriched["seen_key"] = skey
            enriched["_score"] = score_item(enriched, interests, is_local=is_local)
            filtered.append(enriched)

        filtered.sort(key=lambda x: x["_score"], reverse=True)
        return filtered[:limit]

    return {
        "tech": _process(tech_items, is_local=False, limit=max_tech),
        "local": _process(local_items, is_local=True, limit=max_local),
    }
