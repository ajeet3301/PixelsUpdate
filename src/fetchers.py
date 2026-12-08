from __future__ import annotations

import calendar
import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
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
NOISE_KEYWORDS = (
    "nyt strands",
    "wordle",
    "quordle",
    "connections hints",
    "strands hints",
    "minecraft",
    "fortnite",
    "horoscope",
    "coupon",
    "deal of the day",
    "price leak",
    "allegedly leak",
)


def _clean_text(text: str) -> str:
    """Strip HTML tags, unescape HTML entities, and collapse whitespace."""
    no_tags = re.sub(r"<[^>]+>", " ", text or "")
    unescaped = html.unescape(no_tags).replace("\xa0", " ")
    return re.sub(r"\s+", " ", unescaped).strip()


def _is_noise_title(title: str) -> bool:
    low = title.lower()
    return any(kw in low for kw in NOISE_KEYWORDS)


def _parse_entry_datetime(entry: Any) -> datetime | None:
    parsed_struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed_struct:
        return None
    try:
        timestamp = calendar.timegm(parsed_struct)
        return datetime.fromtimestamp(timestamp, tz=UTC)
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
        for entry in feed.entries[:25]:
            title = _clean_text(entry.get("title", ""))
            link = entry.get("link", "").strip()
            published = entry.get("published", "")
            if not title or not link or _is_noise_title(title):
                continue
            publisher = ""
            if isinstance(entry.get("source"), dict):
                publisher = str(entry["source"].get("title") or "").strip()
            snippet = f"Reported by {publisher}" if publisher else "Tech & industry headline"
            items.append(
                {
                    "title": title,
                    "url": link,
                    "source": "Google News Tech",
                    "published": published,
                    "snippet": snippet,
                    "_needs_og": True,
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
        ts = data.get("time")
        published = (
            datetime.fromtimestamp(int(ts), tz=UTC).isoformat()
            if isinstance(ts, (int, float))
            else ""
        )
        return {
            "title": title,
            "url": url,
            "source": "Hacker News",
            "published": published,
            "points": points,
            "comments": comments,
            "snippet": f"{points} points, {comments} comments on Hacker News",
            "_needs_og": bool(data.get("url")),
        }
    except Exception:
        return None


def fetch_hacker_news(limit: int = 15, timeout: int = 8) -> tuple[list[dict[str, Any]], bool]:
    """Fetch top stories from Hacker News Firebase API, keeping points and timestamps."""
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
            upvotes = int(paper.get("upvotes") or entry.get("numUpvotes") or 0)
            if not title or not paper_id:
                continue
            first_sentence = summary.split(". ")[0].strip()
            if first_sentence and not first_sentence.endswith("."):
                first_sentence += "."
            items.append(
                {
                    "title": title,
                    "url": f"https://huggingface.co/papers/{paper_id}",
                    "source": "Hugging Face Papers",
                    "published": entry.get("publishedAt", ""),
                    "upvotes": upvotes,
                    "snippet": (first_sentence or summary)[:240],
                }
            )
        return items, True
    except Exception:
        return [], False


def build_local_query(place: str, interests: list[str]) -> str:
    """Build a Google News search query from the user's place and interests."""
    place_clean = (place or "New Delhi").strip()
    if "delhi" in place_clean.lower() and "ncr" in place_clean.lower():
        location_clause = f'("{place_clean}")'
    else:
        location_clause = f'("{place_clean}" OR "Delhi NCR")'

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


def fetch_local_news(
    place: str,
    interests: list[str],
    timeout: int = 8,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch local tech events and opportunities from Google News RSS (last 7 days)."""
    try:
        query = build_local_query(place, interests)
        rss_url = (
            f"https://news.google.com/rss/search?q={quote_plus(query)}"
            "&hl=en-IN&gl=IN&ceid=IN:en"
        )
        resp = requests.get(
            rss_url,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)

        cutoff = datetime.now(UTC) - timedelta(days=7)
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
                        "snippet": summary[:240],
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
        rows = resp.json().get("data", {}).get("data")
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
            city = str(row.get("city") or "").strip()
            org_name = ""
            if isinstance(row.get("organisation"), dict):
                org_name = str(row["organisation"].get("name") or "").strip()

            deadline = _parse_iso_date(row.get("end_date"))
            prizes = row.get("prizes")
            prize = ""
            if isinstance(prizes, list) and prizes and isinstance(prizes[0], dict) and prizes[0].get("cash"):
                prize = str(prizes[0]["cash"])

            parts = [f"Mode: {mode}"]
            if city:
                parts.append(f"City: {city}")
            if deadline:
                parts.append(f"Deadline: {deadline}")
            if org_name:
                parts.append(f"By {org_name}")
            if prize:
                parts.append(f"Prize: {prize}")

            items.append(
                {
                    "title": title,
                    "url": url,
                    "source": "Unstop",
                    "published": str(row.get("updated_at") or ""),
                    "deadline": deadline,
                    "mode": mode,
                    "city": city,
                    "prize": prize,
                    "snippet": " · ".join(parts),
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
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            json={"type": "application_open", "from": 0, "size": 25},
            timeout=timeout,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits", {}).get("hits")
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
            deadline = _parse_iso_date(src.get("ends_at") or src.get("starts_at"))

            parts = [f"Mode: {mode}"]
            if city and not is_online:
                parts.append(f"Location: {city}")
            if deadline:
                parts.append(f"Ends: {deadline}")

            items.append(
                {
                    "title": title,
                    "url": url,
                    "source": "Devfolio",
                    "published": str(src.get("starts_at") or ""),
                    "deadline": deadline,
                    "mode": mode,
                    "city": f"{city} {state}".strip(),
                    "prize": "",
                    "snippet": " · ".join(parts),
                }
            )
        return items, True
    except Exception:
        return [], False


def filter_hackathons_for_place(items: list[dict[str, Any]], place: str) -> list[dict[str, Any]]:
    """Keep pure online/virtual hackathons plus ones matching whole words in the city field."""
    place_tokens = [p.strip().lower() for p in re.split(r"[,&/]+", place or "") if p.strip()]
    allowed_cities = set(NCR_KEYWORDS) | set(place_tokens)
    kept: list[dict[str, Any]] = []

    for item in items:
        mode = str(item.get("mode", "")).strip().lower()
        city_field = str(item.get("city", "")).strip().lower()
        if mode in ("online", "virtual"):
            kept.append(item)
            continue
        if city_field and any(
            re.search(rf"\b{re.escape(city_kw)}\b", city_field) for city_kw in allowed_cities
        ):
            kept.append(item)
    return kept


def _fetch_og_description(url: str, timeout: int = 3) -> str | None:
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
            allow_redirects=True,
        )
        if resp.status_code != 200:
            return None
        head_html = resp.text[:16000]
        for pattern in (
            r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:description["\']',
            r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']',
        ):
            m = re.search(pattern, head_html, flags=re.IGNORECASE)
            if m:
                desc = _clean_text(m.group(1))
                if len(desc) >= 25:
                    return desc[:240]
        return None
    except Exception:
        return None


def enrich_og_descriptions(items: list[dict[str, Any]], max_items: int = 10, timeout: int = 3) -> None:
    """Concurrently fetch og:description for top candidates lacking rich snippets."""
    targets = [x for x in items[:max_items] if x.get("_needs_og") and x.get("url")]
    if not targets:
        return

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda x: _fetch_og_description(x["url"], timeout=timeout), targets))

    for item, desc in zip(targets, results):
        if desc:
            item["snippet"] = desc


def fetch_shared_sources(timeout: int = 8) -> dict[str, Any]:
    """Fetch shared tech news and hackathons once per run concurrently."""
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_gnews = pool.submit(fetch_google_news_tech, timeout)
        f_hn = pool.submit(fetch_hacker_news, 15, timeout)
        f_hf = pool.submit(fetch_hf_daily_papers, 10, timeout)
        f_unstop = pool.submit(fetch_unstop_hackathons, timeout)
        f_devfolio = pool.submit(fetch_devfolio_hackathons, timeout)

        gnews_items, gnews_ok = f_gnews.result()
        hn_items, hn_ok = f_hn.result()
        hf_items, hf_ok = f_hf.result()
        unstop_items, unstop_ok = f_unstop.result()
        devfolio_items, devfolio_ok = f_devfolio.result()

    return {
        "tech": gnews_items + hn_items + hf_items,
        "hackathons": unstop_items + devfolio_items,
        "source_status": {
            "google_news_tech": gnews_ok,
            "hacker_news": hn_ok,
            "huggingface_papers": hf_ok,
            "unstop": unstop_ok,
            "devfolio": devfolio_ok,
        },
    }
