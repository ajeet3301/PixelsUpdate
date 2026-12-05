from __future__ import annotations

from datetime import date, datetime, timezone
import json
import os
import time
from typing import Any, Callable

import requests

SEEN_TTL_SECONDS = 14 * 86400
ITEM_TTL_SECONDS = 30 * 86400
LAST_BRIEF_TTL_SECONDS = 7 * 86400
BLOB_STATE_PATH = "bot_state.json"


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


def _use_redis() -> bool:
    url, token = _redis_creds()
    return bool(url and token)


def _use_blob() -> bool:
    return bool(os.getenv("UPSTASH_BLOB_TOKEN", "").strip())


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


def _empty_blob_state() -> dict[str, Any]:
    return {
        "profiles": {},
        "seen": {},
        "items": {},
        "last_brief": {},
        "saved": {},
        "health": {},
        "groq": {},
    }


def _prune_blob_state(state: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time())
    base = _empty_blob_state()
    if isinstance(state, dict):
        for k in base:
            if isinstance(state.get(k), dict):
                base[k] = dict(state[k])

    for cid, seen_map in list(base["seen"].items()):
        if isinstance(seen_map, dict):
            base["seen"][cid] = {
                h: exp for h, exp in seen_map.items() if isinstance(exp, (int, float)) and exp > now
            }

    base["items"] = {
        iid: entry
        for iid, entry in base["items"].items()
        if isinstance(entry, dict) and float(entry.get("expires", 0)) > now
    }
    return base


def _blob_read_state() -> dict[str, Any]:
    if not _use_blob():
        return _empty_blob_state()
    try:
        from upstash_blob import BlobError, Bucket

        with Bucket.from_env() as bucket:
            try:
                got = bucket.get(BLOB_STATE_PATH)
                parsed = json.loads(got.content) if got.content else {}
                return _prune_blob_state(parsed)
            except BlobError as exc:
                if exc.code == "not_found":
                    return _empty_blob_state()
                raise
    except Exception:
        return _empty_blob_state()


def _blob_update_state(mutator: Callable[[dict[str, Any]], Any]) -> tuple[Any, bool]:
    if not _use_blob():
        return None, False
    try:
        from upstash_blob import Bucket

        result_holder: dict[str, Any] = {"value": None}

        def _fn(prev: Any) -> dict[str, Any]:
            state = _prune_blob_state(prev if isinstance(prev, dict) else {})
            result_holder["value"] = mutator(state)
            return state

        with Bucket.from_env() as bucket:
            bucket.update_json(BLOB_STATE_PATH, _fn)
        return result_holder["value"], True
    except Exception:
        return None, False


def get_profile(chat_id: str | int) -> dict[str, Any]:
    """Fetch the user's profile from Upstash Redis or Blob, falling back to defaults."""
    if not chat_id:
        return get_default_profile()

    if _use_redis():
        try:
            raw = _redis_command(["GET", f"profile:{chat_id}"])
            if not raw:
                return get_default_profile()
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            return _normalize_profile(parsed)
        except Exception:
            return get_default_profile()

    if _use_blob():
        state = _blob_read_state()
        raw = state["profiles"].get(str(chat_id))
        return _normalize_profile(raw) if raw else get_default_profile()

    return get_default_profile()


def save_profile(chat_id: str | int, profile: dict[str, Any]) -> bool:
    """Persist the user's profile to Upstash Redis or Blob."""
    if not chat_id:
        return False

    normalized = _normalize_profile(profile)
    if _use_redis():
        try:
            result = _redis_command(["SET", f"profile:{chat_id}", json.dumps(normalized)])
            return result == "OK"
        except Exception:
            return False

    if _use_blob():
        _, ok = _blob_update_state(lambda s: s["profiles"].__setitem__(str(chat_id), normalized))
        return ok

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

    if _use_redis():
        try:
            commands = [["EXISTS", f"seen:{chat_id}:{h}"] for h in url_hashes]
            results = _redis_pipeline(commands)
            return {h for h, exists in zip(url_hashes, results) if exists}
        except Exception:
            return set()

    if _use_blob():
        state = _blob_read_state()
        seen_map = state["seen"].get(str(chat_id), {})
        return {h for h in url_hashes if h in seen_map}

    return set()


def mark_seen(chat_id: str | int, url_hashes: list[str]) -> None:
    """Mark URL hashes as seen with NX and 14-day expiry."""
    if not chat_id or not url_hashes:
        return

    if _use_redis():
        try:
            commands = [
                ["SET", f"seen:{chat_id}:{h}", "1", "EX", SEEN_TTL_SECONDS, "NX"]
                for h in url_hashes
            ]
            _redis_pipeline(commands)
        except Exception:
            return
        return

    if _use_blob():
        exp = int(time.time()) + SEEN_TTL_SECONDS

        def _mut(s: dict[str, Any]) -> None:
            cid = str(chat_id)
            bucket = s["seen"].setdefault(cid, {})
            for h in url_hashes:
                bucket.setdefault(h, exp)

        _blob_update_state(_mut)


def save_sent_items(items: list[dict[str, Any]]) -> None:
    """Store sent items under item:{id} with 30-day TTL for feedback and saving."""
    if not items:
        return

    if _use_redis():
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
                commands.append(
                    ["SET", f"item:{item_id}", json.dumps(payload), "EX", ITEM_TTL_SECONDS]
                )
            if commands:
                _redis_pipeline(commands)
        except Exception:
            return
        return

    if _use_blob():
        exp = int(time.time()) + ITEM_TTL_SECONDS

        def _mut(s: dict[str, Any]) -> None:
            for item in items:
                item_id = str(item.get("id", "")).strip()
                if not item_id:
                    continue
                s["items"][item_id] = {
                    "expires": exp,
                    "data": {
                        "title": item.get("title", ""),
                        "url": item.get("url", ""),
                        "summary": item.get("summary", ""),
                        "deadline": item.get("deadline"),
                        "tags": item.get("tags", []),
                    },
                }

        _blob_update_state(_mut)


def get_item(item_id: str) -> dict[str, Any] | None:
    """Retrieve a previously sent item by its 10-char ID."""
    if not item_id:
        return None

    if _use_redis():
        try:
            raw = _redis_command(["GET", f"item:{item_id}"])
            if not raw:
                return None
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    if _use_blob():
        state = _blob_read_state()
        entry = state["items"].get(item_id)
        if isinstance(entry, dict) and isinstance(entry.get("data"), dict):
            return entry["data"]
        return None

    return None


def save_last_brief_ids(chat_id: str | int, item_ids: list[str]) -> None:
    """Store ordered item IDs from the most recent briefing for /save <n>."""
    if not chat_id or not item_ids:
        return

    if _use_redis():
        try:
            _redis_command(
                ["SET", f"last_brief:{chat_id}", json.dumps(item_ids), "EX", LAST_BRIEF_TTL_SECONDS]
            )
        except Exception:
            return
        return

    if _use_blob():
        _blob_update_state(lambda s: s["last_brief"].__setitem__(str(chat_id), item_ids))


def get_last_brief_ids(chat_id: str | int) -> list[str]:
    """Retrieve ordered item IDs from the most recent briefing."""
    if not chat_id:
        return []

    if _use_redis():
        try:
            raw = _redis_command(["GET", f"last_brief:{chat_id}"])
            if not raw:
                return []
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            return [str(x) for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            return []

    if _use_blob():
        state = _blob_read_state()
        ids = state["last_brief"].get(str(chat_id), [])
        return [str(x) for x in ids] if isinstance(ids, list) else []

    return []


def get_saved_items(chat_id: str | int) -> list[dict[str, Any]]:
    """Load saved items list from saved:{chat_id}."""
    if not chat_id:
        return []

    if _use_redis():
        try:
            raw = _redis_command(["GET", f"saved:{chat_id}"])
            if not raw:
                return []
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    if _use_blob():
        state = _blob_read_state()
        items = state["saved"].get(str(chat_id), [])
        return items if isinstance(items, list) else []

    return []


def save_saved_items(chat_id: str | int, items: list[dict[str, Any]]) -> bool:
    """Persist saved items list under saved:{chat_id}."""
    if not chat_id:
        return False

    if _use_redis():
        try:
            result = _redis_command(["SET", f"saved:{chat_id}", json.dumps(items)])
            return result == "OK"
        except Exception:
            return False

    if _use_blob():
        _, ok = _blob_update_state(lambda s: s["saved"].__setitem__(str(chat_id), items))
        return ok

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
    return (True, "Saved ✅") if ok else (False, "Failed to save (storage unavailable)")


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
    """Filter expired items and find items due in 3 days or 1 day (not yet reminded)."""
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
    """Update health:{source} and return the updated health dict."""
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    current: dict[str, Any] = {"last_ok": None, "consecutive_failures": 0, "alerted": False}

    if _use_redis():
        key = f"health:{source}"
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

    if _use_blob():
        def _mut(s: dict[str, Any]) -> dict[str, Any]:
            info = dict(s["health"].get(source) or current)
            if ok:
                info["last_ok"] = now_iso
                info["consecutive_failures"] = 0
                info["alerted"] = False
            else:
                info["consecutive_failures"] = int(info.get("consecutive_failures") or 0) + 1
            s["health"][source] = info
            return info

        val, success = _blob_update_state(_mut)
        return val if success and isinstance(val, dict) else current

    return current


def mark_source_alerted(source: str, health: dict[str, Any]) -> None:
    """Mark that the 3-day failure streak alert has been sent for this source."""
    updated = {**health, "alerted": True}
    if _use_redis():
        try:
            _redis_command(["SET", f"health:{source}", json.dumps(updated)])
        except Exception:
            return
        return

    if _use_blob():
        _blob_update_state(lambda s: s["health"].__setitem__(source, updated))


def get_all_source_health(sources: list[str]) -> dict[str, dict[str, Any]]:
    """Fetch health records for all tracked sources."""
    out: dict[str, dict[str, Any]] = {}
    if _use_redis():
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

    if _use_blob():
        state = _blob_read_state()
        for src in sources:
            info = state["health"].get(src)
            out[src] = info if isinstance(info, dict) else {"last_ok": None, "consecutive_failures": 0}
        return out

    for src in sources:
        out[src] = {"last_ok": None, "consecutive_failures": 0}
    return out


def record_groq_status(status: dict[str, Any]) -> None:
    """Persist last Groq execution status for /status reporting."""
    payload = {
        **status,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if _use_redis():
        try:
            _redis_command(["SET", "health:groq", json.dumps(payload)])
        except Exception:
            return
        return

    if _use_blob():
        _blob_update_state(lambda s: s.__setitem__("groq", payload))


def get_groq_status() -> dict[str, Any]:
    """Retrieve last recorded Groq execution status."""
    if _use_redis():
        try:
            raw = _redis_command(["GET", "health:groq"])
            if raw:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass

    if _use_blob():
        state = _blob_read_state()
        if isinstance(state.get("groq"), dict) and state["groq"]:
            return state["groq"]

    return {"ok": None, "model": "unknown", "fallback": False, "error": None}
