from __future__ import annotations

import json
import os
import re
from typing import Any

import requests

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_PRIMARY_MODEL = "llama-3.3-70b-versatile"
DEFAULT_FALLBACK_MODEL = "llama-3.1-8b-instant"


def _get_models() -> tuple[str, str]:
    primary = os.getenv("GROQ_PRIMARY_MODEL", "").strip() or DEFAULT_PRIMARY_MODEL
    fallback = os.getenv("GROQ_FALLBACK_MODEL", "").strip() or DEFAULT_FALLBACK_MODEL
    return primary, fallback


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return cleaned


def _truncate_words(text: str, max_words: int = 30) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]).rstrip(".,;:") + "..."


def _raw_fallback(
    candidates: dict[str, list[dict[str, Any]]],
    max_tech: int = 10,
    max_local: int = 4,
) -> dict[str, list[dict[str, Any]]]:
    """Return top ranked candidates formatted without an LLM."""
    tech_out: list[dict[str, Any]] = []
    for item in candidates.get("tech", [])[:max_tech]:
        snippet = item.get("snippet") or f"Top story from {item.get('source', 'Tech News')}"
        tech_out.append(
            {
                "id": item["id"],
                "title": item["title"],
                "summary": _truncate_words(str(snippet), 28),
                "url": item["url"],
            }
        )

    local_out: list[dict[str, Any]] = []
    for item in candidates.get("local", [])[:max_local]:
        snippet = item.get("snippet") or item.get("published") or "Local tech opportunity"
        local_out.append(
            {
                "id": item["id"],
                "title": item["title"],
                "summary": _truncate_words(str(snippet), 28),
                "url": item["url"],
            }
        )

    return {"tech": tech_out, "local": local_out}


def _build_prompt(
    candidates: dict[str, list[dict[str, Any]]],
    user: dict[str, Any],
) -> str:
    name = user.get("name", "Friend")
    interests = ", ".join(user.get("interests", ["tech", "AI", "hackathons", "internships"]))
    place = user.get("place", "New Delhi")
    tone = user.get("tone", "concise")

    tech_payload = [
        {
            "id": x["id"],
            "title": x["title"],
            "source": x.get("source", ""),
            "snippet": x.get("snippet", ""),
        }
        for x in candidates.get("tech", [])
    ]
    local_payload = [
        {
            "id": x["id"],
            "title": x["title"],
            "source": x.get("source", ""),
            "deadline": x.get("deadline"),
            "mode": x.get("mode", ""),
            "snippet": x.get("snippet", ""),
        }
        for x in candidates.get("local", [])
    ]

    tone_note = (
        "Keep summaries crisp and 1-line."
        if tone == "concise"
        else "Include slightly richer context while staying under 35 words."
    )

    return (
        f"You are curating a daily morning briefing for {name}.\n"
        f"Interests: {interests}\n"
        f"Place: {place}\n"
        f"Tone: {tone}. {tone_note}\n\n"
        "Instructions:\n"
        "1. Select up to 10 highest-signal items from TECH_CANDIDATES: prioritise world-changing tech breakthroughs, important AI research papers (Hugging Face Papers), and major engineering/industry news. Skip trivial gadget leaks or gaming guides.\n"
        "2. Select up to 4 items from LOCAL_CANDIDATES; prioritise genuine tech hackathons with upcoming deadlines, workshops, or internships.\n"
        "3. Summarise each in under 35 words. If an item has no description/snippet, restate the headline clearly without inventing facts.\n"
        "4. Refer to items ONLY by their exact provided `id`. Do NOT include URLs in your JSON.\n"
        "5. Return STRICT JSON only:\n"
        '{"tech": [{"id": "...", "title": "...", "summary": "..."}], '
        '"local": [{"id": "...", "title": "...", "summary": "..."}]}\n\n'
        f"TECH_CANDIDATES:\n{json.dumps(tech_payload, ensure_ascii=False)}\n\n"
        f"LOCAL_CANDIDATES:\n{json.dumps(local_payload, ensure_ascii=False)}"
    )


def _call_groq(api_key: str, model: str, prompt: str, timeout: int = 20) -> tuple[int, str | None, str | None]:
    resp = requests.post(
        GROQ_API_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a precise tech news editor that outputs strictly valid JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        return resp.status_code, None, f"HTTP {resp.status_code}"
    return 200, resp.json()["choices"][0]["message"]["content"], None


def _reattach_urls(
    parsed: dict[str, Any],
    candidates: dict[str, list[dict[str, Any]]],
    max_tech: int = 10,
    max_local: int = 4,
) -> dict[str, list[dict[str, Any]]]:
    """Map model-returned IDs back to the real candidate URLs."""
    by_id: dict[str, dict[str, Any]] = {
        item["id"]: item
        for bucket in ("tech", "local")
        for item in candidates.get(bucket, [])
    }

    def _map_bucket(raw_list: Any, limit: int) -> list[dict[str, Any]]:
        if not isinstance(raw_list, list):
            return []
        mapped: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            item_id = str(entry.get("id", "")).strip()
            if not item_id or item_id in seen_ids or item_id not in by_id:
                continue
            orig = by_id[item_id]
            title = str(entry.get("title") or orig["title"]).strip()
            summary = str(entry.get("summary") or orig.get("snippet", "")).strip()
            if not title or not summary:
                continue
            seen_ids.add(item_id)
            mapped.append(
                {
                    "id": item_id,
                    "title": title,
                    "summary": _truncate_words(summary, 34),
                    "url": orig["url"],
                }
            )
            if len(mapped) >= limit:
                break
        return mapped

    return {
        "tech": _map_bucket(parsed.get("tech"), max_tech),
        "local": _map_bucket(parsed.get("local"), max_local),
    }


def summarize_briefing(
    candidates: dict[str, list[dict[str, Any]]],
    user: dict[str, Any],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """Summarize ranked candidates with Groq free models, falling back on any non-200."""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return (
            _raw_fallback(candidates),
            {"ok": False, "model": "none", "fallback": True, "error": "GROQ_API_KEY missing"},
        )

    primary_model, fallback_model = _get_models()
    prompt = _build_prompt(candidates, user)
    content: str | None = None
    used_model = primary_model
    last_error: str | None = None

    try:
        status, content, last_error = _call_groq(api_key, primary_model, prompt)
        if status != 200:
            used_model = fallback_model
            status2, content2, err2 = _call_groq(api_key, fallback_model, prompt)
            if status2 == 200:
                content = content2
                last_error = None
            else:
                last_error = f"{primary_model} {last_error}; {fallback_model} {err2}"
    except Exception as exc:
        last_error = type(exc).__name__
        try:
            used_model = fallback_model
            status2, content2, err2 = _call_groq(api_key, fallback_model, prompt)
            if status2 == 200:
                content = content2
                last_error = None
            else:
                last_error = f"{last_error}; {fallback_model} {err2}"
        except Exception as exc2:
            last_error = f"{last_error}; {type(exc2).__name__}"
            content = None

    if not content:
        return (
            _raw_fallback(candidates),
            {"ok": False, "model": used_model, "fallback": True, "error": last_error},
        )

    try:
        parsed = json.loads(_strip_code_fences(content))
        mapped = _reattach_urls(parsed, candidates)
        if not mapped["tech"] and candidates.get("tech"):
            return (
                _raw_fallback(candidates),
                {"ok": False, "model": used_model, "fallback": True, "error": "Empty tech output"},
            )
        return mapped, {"ok": True, "model": used_model, "fallback": False, "error": None}
    except Exception as exc:
        return (
            _raw_fallback(candidates),
            {"ok": False, "model": used_model, "fallback": True, "error": f"JSON parse: {type(exc).__name__}"},
        )
