from __future__ import annotations

from datetime import date, datetime, timezone
import json
import os
from typing import Any

import requests

SEEN_TTL_SECONDS = 14 * 86400
ITEM_TTL_SECONDS = 30 * 86400
LAST_BRIEF_TTL_SECONDS = 7 * 86400


def _parse_interests(raw: str) -> list[str]:
    items = [item.strip() for item in raw.split(",") if item.strip()]
    return items or ["tech", "AI", "hackathons", "internships"]


def get_default_profile() -> dict[str, Any]:
    """Build the default user profile from environment variables or built-in defaults."""
    default_name = os.getenv("DEFAULT_NAME", "").strip() or "Ajeet"
    raw_interests = os.getenv("DEFAULT_INTERESTS", "").strip()
    interests = (
        _parse_interests(raw_interests)
        if raw_interests
        else ["tech", "AI", "hackathons", "internships"]
    )
    return {
        "name": default_name,
        "interests": interests,
        "location": "Greater Noida, Delhi NCR",
        "tone": "concise",
        "max_tech_items": 5,
        "max_local_items": 4,
        "paused": False,
        "weights": {},
    }


def _normalize_profile(data: dict[str, Any]) -> dict[str, Any]:
    """Merge stored profile data with defaults to ensure all required keys exist."""
    profile = get_default_profile()
    if not isinstance(data, dict):
        return profile

    if isinstance(data.get("name"), str) and data["name"].strip():
        profile["name"] = data["name"].strip()

    if isinstance(data.get("interests"), list):
        cleaned = [str(x).strip() for x in data["interests"] if str(x).strip()]
        if cleaned:
            profile["interests"] = cleaned

    if isinstance(data.get("location"), str) and data["location"].strip():
        profile["location"] = data["location"].strip()

    if data.get("tone") in ("concise", "detailed"):
        profile["tone"] = data["tone"]

    if isinstance(data.get("max_tech_items"), int) and 1 <= data["max_tech_items"] <= 10:
        profile["max_tech_items"] = data["max_tech_items"]

    if isinstance(data.get("max_local_items"), int) and 1 <= data["max_local_items"] <= 10:
        profile["max_local_items"] = data["max_local_items"]

    if isinstance(data.get("paused"), bool):
        profile["paused"] = data["paused"]

    if isinstance(data.get("weights"), dict):
        weights: dict[str, int] = {}
        for k, v in data["weights"].items():
            if isinstance(k, str) and isinstance(v, (int, float)):
                weights[k.strip().lower()] = max(-10, min(10, int(v)))
        profile["weights"] = weights

    return profile


def _redis_creds() -> tuple[str, str]:
    url = os.getenv("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()
    return url, token


def _redis_command(command: list[Any], timeout: int = 5) -> Any:
    url, token = _redis_creds()
    if not url or not token:
        return None

    resp = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json=command,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json().get("result")


def _redis_pipeline(commands: list[list[Any]], timeout: int = 5) -> list[Any]:
    url, token = _redis_creds()
    if not url or not token or not commands:
        return []

    resp = requests.post(
        f"{url}/pipeline",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json=commands,
        timeout=timeout,
    )
    resp.raise_for_status()
    rows = resp.json()
    if not isinstance(rows, list):
        return []
    return [row.get("result") if isinstance(row, dict) else None for row in rows]


def get_profile(chat_id: str | int) -> dict[str, Any]:
    """Fetch the user's profile from Upstash Redis, falling back to defaults on error."""
    if not chat_id:
        return get_default_profile()

    try:
        raw = _redis_command(["GET", f"profile:{chat_id}"])
        if not raw:
            return get_default_profile()
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return _normalize_profile(parsed)
    except Exception:
        return get_default_profile()


def save_profile(chat_id: str | int, profile: dict[str, Any]) -> bool:
    """Persist the user's profile to Upstash Redis."""
    if not chat_id:
        return False

    normalized = _normalize_profile(profile)
    try:
        result = _redis_command(["SET", f"profile:{chat_id}", json.dumps(normalized)])
        return result == "OK"
    except Exception:
        return False


def update_profile(chat_id: str | int, updates: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Load, update, and save a user's profile."""
    current = get_profile(chat_id)
    current.update(updates)
    normalized = _normalize_profile(current)
    saved = save_profile(chat_id, normalized)
    return normalized, saved


def apply_weight_delta(profile: dict[str, Any], tags: list[str], delta: int) -> dict[str, Any]:
    """Adjust profile.weights for each tag by delta, clamped to [-10, 10]."""
    updated = _normalize_profile(profile)
    weights = dict(updated.get("weights", {}))
    for tag in tags:
        clean = str(tag).strip().lower()
        if not clean:
            continue
        new_val = max(-10, min(10, int(weights.get(clean, 0)) + delta))
        weights[clean] = new_val
    updated["weights"] = weights
    return updated


def apply_feedback_weight(
    chat_id: str | int,
    tags: list[str],
    delta: int,
) -> tuple[dict[str, Any], bool]:
    """Load profile, adjust tag weights by delta (+1/-1), and persist."""
    current = get_profile(chat_id)
    updated = apply_weight_delta(current, tags, delta)
    saved = save_profile(chat_id, updated)
    return updated, saved


def get_seen_hashes(chat_id: str | int, url_hashes: list[str]) -> set[str]:
    """Return the subset of url_hashes already marked seen for chat_id."""
    if not chat_id or not url_hashes:
        return set()
    try:
        commands = [["EXISTS", f"seen:{chat_id}:{h}"] for h in url_hashes]
        results = _redis_pipeline(commands)
        return {h for h, exists in zip(url_hashes, results) if exists}
    except Exception:
        return set()


def mark_seen(chat_id: str | int, url_hashes: list[str]) -> None:
    """Mark URL hashes as seen with NX and 14-day expiry."""
    if not chat_id or not url_hashes:
        return
    try:
        commands = [
            ["SET", f"seen:{chat_id}:{h}", "1", "EX", SEEN_TTL_SECONDS, "NX"]
            for h in url_hashes
        ]
        _redis_pipeline(commands)
    except Exception:
        return


def save_sent_items(items: list[dict[str, Any]]) -> None:
    """Store sent items under item:{id} with 30-day TTL for feedback and saving."""
    if not items:
        return
    try:
        commands: list[list[Any]] = []
        for item in items:
            item_id = str(item.get("id", "")).strip()
            if not item_id:
                continue
            payload = {
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "summary": item.get("summary", ""),
                "deadline": item.get("deadline"),
                "tags": item.get("tags", []),
            }
            commands.append(["SET", f"item:{item_id}", json.dumps(payload), "EX", ITEM_TTL_SECONDS])
        if commands:
            _redis_pipeline(commands)
    except Exception:
        return


def get_item(item_id: str) -> dict[str, Any] | None:
    """Retrieve a previously sent item by its 10-char ID."""
    if not item_id:
        return None
    try:
        raw = _redis_command(["GET", f"item:{item_id}"])
        if not raw:
            return None
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def save_last_brief_ids(chat_id: str | int, item_ids: list[str]) -> None:
    """Store ordered item IDs from the most recent briefing for /save <n>."""
    if not chat_id or not item_ids:
        return
    try:
        _redis_command(
            ["SET", f"last_brief:{chat_id}", json.dumps(item_ids), "EX", LAST_BRIEF_TTL_SECONDS]
        )
    except Exception:
        return


def get_last_brief_ids(chat_id: str | int) -> list[str]:
    """Retrieve ordered item IDs from the most recent briefing."""
    if not chat_id:
        return []
    try:
        raw = _redis_command(["GET", f"last_brief:{chat_id}"])
        if not raw:
            return []
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return [str(x) for x in parsed] if isinstance(parsed, list) else []
    except Exception:
        return []


def get_saved_items(chat_id: str | int) -> list[dict[str, Any]]:
    """Load saved items list from saved:{chat_id}."""
    if not chat_id:
        return []
    try:
        raw = _redis_command(["GET", f"saved:{chat_id}"])
        if not raw:
            return []
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def save_saved_items(chat_id: str | int, items: list[dict[str, Any]]) -> bool:
    """Persist saved items list under saved:{chat_id}."""
    if not chat_id:
        return False
    try:
        result = _redis_command(["SET", f"saved:{chat_id}", json.dumps(items)])
        return result == "OK"
    except Exception:
        return False


def add_saved_item(chat_id: str | int, item_id: str, item: dict[str, Any]) -> tuple[bool, str]:
    """Add an item to saved:{chat_id}, skipping duplicates."""
    saved = get_saved_items(chat_id)
    if any(str(x.get("id")) == item_id for x in saved):
        return True, "Already saved ✅"

    saved.append(
        {
            "id": item_id,
            "title": str(item.get("title", "")).strip(),
            "url": str(item.get("url", "")).strip(),
            "deadline": item.get("deadline"),
            "reminded": [],
        }
    )
    ok = save_saved_items(chat_id, saved)
    return (True, "Saved ✅") if ok else (False, "Failed to save (Redis unavailable)")


def remove_saved_item(chat_id: str | int, index_1_based: int) -> dict[str, Any] | None:
    """Remove a 1-based item from saved:{chat_id} and return it."""
    saved = get_saved_items(chat_id)
    if index_1_based < 1 or index_1_based > len(saved):
        return None
    removed = saved.pop(index_1_based - 1)
    save_saved_items(chat_id, saved)
    return removed


def compute_deadline_reminders(
    saved_items: list[dict[str, Any]],
    today_ist: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Filter expired items and find items due in 3 days or 1 day (not yet reminded).

    Returns (updated_saved_items, due_reminders, changed).
    """
    updated_saved: list[dict[str, Any]] = []
    due_reminders: list[dict[str, Any]] = []
    changed = False

    for entry in saved_items:
        if not isinstance(entry, dict):
            continue
        deadline_raw = entry.get("deadline")
        if not deadline_raw:
            updated_saved.append(entry)
            continue

        try:
            dl_date = date.fromisoformat(str(deadline_raw)[:10])
        except Exception:
            updated_saved.append(entry)
            continue

        days_left = (dl_date - today_ist).days
        if days_left < 0:
            changed = True
            continue

        reminded = list(entry.get("reminded") or [])
        if days_left in (3, 1) and days_left not in reminded:
            due_reminders.append(
                {
                    "id": entry.get("id", ""),
                    "title": entry.get("title", ""),
                    "url": entry.get("url", ""),
                    "deadline": dl_date.isoformat(),
                    "days_left": days_left,
                }
            )
            reminded.append(days_left)
            entry = {**entry, "reminded": reminded}
            changed = True

        updated_saved.append(entry)

    return updated_saved, due_reminders, changed


def process_deadline_reminders(
    chat_id: str | int,
    today_ist: date,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Check saved:{chat_id}, prune expired deadlines, and return 3-day / 1-day reminders."""
    saved = get_saved_items(chat_id)
    if not saved:
        return []
    updated_saved, due_reminders, changed = compute_deadline_reminders(saved, today_ist)
    if changed and not dry_run:
        save_saved_items(chat_id, updated_saved)
    return due_reminders


def record_source_health(source: str, ok: bool) -> dict[str, Any]:
    """Update health:{source} in Redis and return the updated health dict."""
    key = f"health:{source}"
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    current: dict[str, Any] = {"last_ok": None, "consecutive_failures": 0, "alerted": False}

    try:
        raw = _redis_command(["GET", key])
        if raw:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, dict):
                current.update(parsed)
    except Exception:
        pass

    if ok:
        current["last_ok"] = now_iso
        current["consecutive_failures"] = 0
        current["alerted"] = False
    else:
        current["consecutive_failures"] = int(current.get("consecutive_failures") or 0) + 1

    try:
        _redis_command(["SET", key, json.dumps(current)])
    except Exception:
        pass
    return current


def mark_source_alerted(source: str, health: dict[str, Any]) -> None:
    """Mark that the 3-day failure streak alert has been sent for this source."""
    updated = {**health, "alerted": True}
    try:
        _redis_command(["SET", f"health:{source}", json.dumps(updated)])
    except Exception:
        return


def get_all_source_health(sources: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch health records for all tracked sources."""
    out: dict[str, dict[str, Any]] = {}
    try:
        results = _redis_pipeline([["GET", f"health:{s}"] for s in sources])
        for src, raw in zip(sources, results):
            if raw:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed, dict):
                    out[src] = parsed
                    continue
            out[src] = {"last_ok": None, "consecutive_failures": 0}
    except Exception:
        for src in sources:
            out[src] = {"last_ok": None, "consecutive_failures": 0}
    return out


def record_groq_status(status: dict[str, Any]) -> None:
    """Persist last Groq execution status for /status reporting."""
    try:
        payload = {
            **status,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        _redis_command(["SET", "health:groq", json.dumps(payload)])
    except Exception:
        return


def get_groq_status() -> dict[str, Any]:
    """Retrieve last recorded Groq execution status."""
    try:
        raw = _redis_command(["GET", "health:groq"])
        if raw:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, dict):
                return parsed
    except Exception:
        pass
    return {"ok": None, "model": "unknown", "fallback": False, "error": None}
