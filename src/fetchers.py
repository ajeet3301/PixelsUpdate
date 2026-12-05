from __future__ import annotations

import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import html
import re
from typing import Any
from urllib.parse import quote_plus

import feedparser
import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
GOOGLE_TECH_RSS = (
    "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY"
    "?hl=en-IN&gl=IN&ceid=IN:en"
)
HN_TOP_STORIES_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"
HF_DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"
UNSTOP_SEARCH_URL = (
    "https://unstop.com/api/public/opportunity/search-result"
    "?opportunity=hackathons&per_page=20&oppstatus=open"
)
DEVFOLIO_SEARCH_URL = "https://api.devfolio.co/api/search/hackathons"

DEFAULT_LOCAL_TERMS = (
    'hackathon OR "tech event" OR "AI summit" OR workshop OR internship OR developer'
)
NCR_KEYWORDS = ("delhi", "ncr", "noida", "greater noida", "gurugram", "gurgaon")


def _clean_text(text: str) -> str:
    """Strip HTML tags, unescape HTML entities, and collapse whitespace."""
    no_tags = re.sub(r"<[^>]+>", " ", text or "")
    unescaped = html.unescape(no_tags).replace("\xa0", " ")
    return re.sub(r"\s+", " ", unescaped).strip()


def _parse_entry_datetime(entry: Any) -> datetime | None:
    parsed_struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_struct:
        return None
    try:
        timestamp = calendar.timegm(parsed_struct)
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except Exception:
        return None


def _parse_iso_date(raw: Any) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.date().isoformat()
    except Exception:
        match = re.match(r"^(\d{4}-\d{2}-\d{2})", raw.strip())
        return match.group(1) if match else None


def _is_ncr_or_online(mode: str, location_text: str) -> bool:
    combined = f"{mode} {location_text}".lower()
    if "online" in combined or "hybrid" in combined or "virtual" in combined:
        return True
    return any(city in combined for city in NCR_KEYWORDS)


def fetch_google_news_tech(timeout: int = 8) -> tuple[list[dict[str, Any]], bool]:
    """Fetch top technology headlines from Google News India RSS."""
    try:
        resp = requests.get(
            GOOGLE_TECH_RSS,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        items: list[dict[str, Any]] = []
        for entry in feed.entries[:15]:
            title = _clean_text(entry.get("title", ""))
            link = entry.get("link", "").strip()
            summary = _clean_text(entry.get("summary", ""))
            published = entry.get("published", "")
            if title and link:
                items.append(
                    {
                        "title": title,
                        "url": link,
                        "source": "Google News Tech",
                        "published": published,
                        "snippet": summary[:280],
                    }
                )
        return items, True
    except Exception:
        return [], False


def _fetch_hn_item(item_id: int, timeout: int = 8) -> dict[str, Any] | None:
    try:
        resp = requests.get(
            HN_ITEM_URL.format(item_id=item_id),
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict) or data.get("type") != "story":
            return None
        title = _clean_text(data.get("title", ""))
        url = (data.get("url") or f"https://news.ycombinator.com/item?id={item_id}").strip()
        if not title:
            return None
        points = int(data.get("score") or 0)
        comments = int(data.get("descendants") or 0)
        return {
            "title": title,
            "url": url,
            "source": "Hacker News",
            "published": "",
            "points": points,
            "comments": comments,
            "snippet": f"{points} points, {comments} comments on Hacker News",
        }
    except Exception:
        return None


def fetch_hacker_news(limit: int = 15, timeout: int = 8) -> tuple[list[dict[str, Any]], bool]:
    """Fetch top stories from Hacker News Firebase API, keeping points and comments."""
    try:
        resp = requests.get(
            HN_TOP_STORIES_URL,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        story_ids = resp.json()
        if not isinstance(story_ids, list):
            return [], False

        top_ids = [int(sid) for sid in story_ids[:limit]]
        items: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for item in pool.map(lambda sid: _fetch_hn_item(sid, timeout=timeout), top_ids):
                if item:
                    items.append(item)
        return items, len(items) > 0
    except Exception:
        return [], False


def fetch_hf_daily_papers(limit: int = 10, timeout: int = 8) -> tuple[list[dict[str, Any]], bool]:
    """Fetch trending AI research papers from Hugging Face Daily Papers."""
    try:
        resp = requests.get(
            HF_DAILY_PAPERS_URL,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        papers = resp.json()
        if not isinstance(papers, list):
            return [], False

        items: list[dict[str, Any]] = []
        for entry in papers[:limit]:
            paper = entry.get("paper") if isinstance(entry, dict) else None
            if not isinstance(paper, dict):
                continue
            paper_id = str(paper.get("id", "")).strip()
            title = _clean_text(paper.get("title", "") or entry.get("title", ""))
            summary = _clean_text(paper.get("summary", ""))
            if not title or not paper_id:
                continue
            items.append(
                {
                    "title": title,
                    "url": f"https://huggingface.co/papers/{paper_id}",
                    "source": "Hugging Face Papers",
                    "published": entry.get("publishedAt", ""),
                    "snippet": summary[:280],
                }
            )
        return items, True
    except Exception:
        return [], False


def build_local_query(location: str, interests: list[str]) -> str:
    """Build a Google News search query from the user's saved location and interests."""
    loc_clean = (location or "").strip()
    if not loc_clean or loc_clean.lower() == "greater noida, delhi ncr":
        location_clause = '("Greater Noida" OR "Noida" OR "Delhi NCR")'
    else:
        parts = [p.strip() for p in re.split(r"[,&/]+", loc_clean) if p.strip()]
        quoted_parts = [f'"{p}"' for p in parts[:4]]
        location_clause = f"({' OR '.join(quoted_parts)})" if quoted_parts else '("Delhi NCR")'

    extra_terms = [
        f'"{i.strip()}"' if " " in i.strip() else i.strip()
        for i in interests
        if i.strip() and i.strip().lower() not in {"tech", "ai", "hackathons", "internships"}
    ]
    if extra_terms:
        topic_clause = f"({DEFAULT_LOCAL_TERMS} OR {' OR '.join(extra_terms[:4])})"
    else:
        topic_clause = f"({DEFAULT_LOCAL_TERMS})"

    return f"{location_clause} AND {topic_clause}"


def fetch_local_opportunities(
    location: str,
    interests: list[str],
    timeout: int = 8,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch local tech events and opportunities from Google News RSS (last 7 days)."""
    try:
        query = build_local_query(location, interests)
        encoded_query = quote_plus(query)
        rss_url = (
            f"https://news.google.com/rss/search?q={encoded_query}"
            "&hl=en-IN&gl=IN&ceid=IN:en"
        )
        resp = requests.get(
            rss_url,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)

        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        items: list[dict[str, Any]] = []
        for entry in feed.entries[:20]:
            published_dt = _parse_entry_datetime(entry)
            if published_dt is not None and published_dt < cutoff:
                continue

            title = _clean_text(entry.get("title", ""))
            link = entry.get("link", "").strip()
            summary = _clean_text(entry.get("summary", ""))
            published = entry.get("published", "")
            if title and link:
                items.append(
                    {
                        "title": title,
                        "url": link,
                        "source": "Local Tech News",
                        "published": published,
                        "snippet": summary[:280],
                    }
                )
        return items, True
    except Exception:
        return [], False


def fetch_unstop_hackathons(timeout: int = 8) -> tuple[list[dict[str, Any]], bool]:
    """Fetch upcoming hackathons from Unstop's public JSON search endpoint."""
    try:
        resp = requests.get(
            UNSTOP_SEARCH_URL,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        rows = payload.get("data", {}).get("data")
        if not isinstance(rows, list):
            return [], False

        items: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = _clean_text(str(row.get("title", "")))
            seo_url = str(row.get("seo_url") or "").strip()
            public_url = str(row.get("public_url") or "").strip()
            url = seo_url or (f"https://unstop.com/{public_url.lstrip('/')}" if public_url else "")
            if not title or not url:
                continue

            mode = str(row.get("region") or "").strip().lower() or "online"
            org_name = ""
            if isinstance(row.get("organisation"), dict):
                org_name = str(row["organisation"].get("name") or "").strip()

            location_text = f"{title} {org_name}"
            if not _is_ncr_or_online(mode, location_text):
                continue

            deadline = _parse_iso_date(row.get("end_date"))
            prizes = row.get("prizes")
            prize_note = ""
            if isinstance(prizes, list) and prizes:
                first_prize = prizes[0]
                if isinstance(first_prize, dict) and first_prize.get("cash"):
                    prize_note = f"Prize: {first_prize['cash']}"

            snippet_parts = [f"Mode: {mode}"]
            if deadline:
                snippet_parts.append(f"Deadline: {deadline}")
            if org_name:
                snippet_parts.append(f"By {org_name}")
            if prize_note:
                snippet_parts.append(prize_note)

            items.append(
                {
                    "title": title,
                    "url": url,
                    "source": "Unstop",
                    "published": str(row.get("updated_at") or ""),
                    "deadline": deadline,
                    "mode": mode,
                    "snippet": " · ".join(snippet_parts),
                }
            )
        return items, True
    except Exception:
        return [], False


def fetch_devfolio_hackathons(timeout: int = 8) -> tuple[list[dict[str, Any]], bool]:
    """Fetch upcoming hackathons from Devfolio's public search endpoint."""
    try:
        resp = requests.post(
            DEVFOLIO_SEARCH_URL,
            headers={**{"User-Agent": USER_AGENT}, "Accept": "application/json"},
            json={"type": "application_open", "from": 0, "size": 25},
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        hits = payload.get("hits", {}).get("hits")
        if not isinstance(hits, list):
            return [], False

        items: list[dict[str, Any]] = []
        for hit in hits:
            src = hit.get("_source") if isinstance(hit, dict) else None
            if not isinstance(src, dict):
                continue
            title = _clean_text(str(src.get("name", "")))
            slug = str(src.get("slug", "")).strip()
            if not title or not slug:
                continue
            url = f"https://{slug}.devfolio.co/"
            is_online = bool(src.get("is_online"))
            city = str(src.get("city") or "").strip()
            state = str(src.get("state") or "").strip()
            mode = "online" if is_online else (city or "offline")
            location_text = f"{city} {state}"

            if not _is_ncr_or_online(mode, location_text):
                continue

            deadline = _parse_iso_date(src.get("ends_at") or src.get("starts_at"))
            snippet_parts = [f"Mode: {mode}"]
            if city and not is_online:
                snippet_parts.append(f"Location: {city}")
            if deadline:
                snippet_parts.append(f"Ends: {deadline}")

            items.append(
                {
                    "title": title,
                    "url": url,
                    "source": "Devfolio",
                    "published": str(src.get("starts_at") or ""),
                    "deadline": deadline,
                    "mode": mode,
                    "snippet": " · ".join(snippet_parts),
                }
            )
        return items, True
    except Exception:
        return [], False


def fetch_all_sources(
    profile: dict[str, Any],
    timeout: int = 8,
) -> dict[str, Any]:
    """Concurrently fetch all tech, local, and hackathon sources with per-source status."""
    location = str(profile.get("location", "Greater Noida, Delhi NCR"))
    interests = list(profile.get("interests", ["tech", "AI", "hackathons", "internships"]))

    with ThreadPoolExecutor(max_workers=6) as pool:
        f_gnews = pool.submit(fetch_google_news_tech, timeout)
        f_hn = pool.submit(fetch_hacker_news, 15, timeout)
        f_hf = pool.submit(fetch_hf_daily_papers, 10, timeout)
        f_local = pool.submit(fetch_local_opportunities, location, interests, timeout)
        f_unstop = pool.submit(fetch_unstop_hackathons, timeout)
        f_devfolio = pool.submit(fetch_devfolio_hackathons, timeout)

        gnews_items, gnews_ok = f_gnews.result()
        hn_items, hn_ok = f_hn.result()
        hf_items, hf_ok = f_hf.result()
        local_items, local_ok = f_local.result()
        unstop_items, unstop_ok = f_unstop.result()
        devfolio_items, devfolio_ok = f_devfolio.result()

    source_status = {
        "google_news_tech": gnews_ok,
        "hacker_news": hn_ok,
        "huggingface_papers": hf_ok,
        "google_news_local": local_ok,
        "unstop": unstop_ok,
        "devfolio": devfolio_ok,
    }

    return {
        "tech": gnews_items + hn_items + hf_items,
        "local": unstop_items + devfolio_items + local_items,
        "source_status": source_status,
    }
