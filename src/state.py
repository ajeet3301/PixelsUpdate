from __future__ import annotations

import json
import os
import time
from typing import Any

import requests

GIST_API_URL = "https://api.github.com/gists/{gist_id}"
GIST_FILENAME = "users.json"
SEEN_TTL_SECONDS = 14 * 86400
MAX_NAME_LENGTH = 40
MAX_INTERESTS_COUNT = 10
MAX_INTEREST_LENGTH = 30

_batch_state: dict[str, Any] | None = None
_batch_ok: bool = False
_batch_dirty: bool = False


def _parse_interests(raw: str) -> list[str]:
    items = [x.strip()[:MAX_INTEREST_LENGTH] for x in raw.split(",") if x.strip()]
    return items[:MAX_INTERESTS_COUNT] or ["tech", "AI", "hackathons", "internships"]


def get_max_users() -> int:
    try:
        val = int(os.getenv("MAX_USERS", "3").strip())
        return max(1, val)
    except Exception:
        return 3


def get_default_user() -> dict[str, Any]:
    """Build neutral default user profile from environment variables."""
    name = (os.getenv("DEFAULT_NAME", "").strip() or "Friend")[:MAX_NAME_LENGTH]
    place = os.getenv("DEFAULT_PLACE", "").strip() or "New Delhi"
    raw_interests = os.getenv("DEFAULT_INTERESTS", "").strip()
    interests = (
        _parse_interests(raw_interests)
        if raw_interests
        else ["tech", "AI", "hackathons", "internships"]
    )
    return {
        "name": name,
        "place": place,
        "lat": 28.6139,
        "lon": 77.2090,
        "interests": interests,
        "tone": "concise",
        "mode": "both",
        "paused": False,
        "seen": {},
        "last_brief": None,
        "pending_step": None,
    }


def prune_seen(
    seen_map: dict[str, Any] | None,
    now_epoch: int | None = None,
    ttl_seconds: int = SEEN_TTL_SECONDS,
) -> dict[str, int]:
    """Drop seen URL hashes older than 14 days."""
    if not isinstance(seen_map, dict):
        return {}
    now = int(time.time()) if now_epoch is None else int(now_epoch)
    cutoff = now - ttl_seconds
    cleaned: dict[str, int] = {}
    for k, ts in seen_map.items():
        if isinstance(k, str) and isinstance(ts, (int, float)) and int(ts) >= cutoff:
            cleaned[k] = int(ts)
    return cleaned


def normalize_user(data: dict[str, Any] | None) -> dict[str, Any]:
    """Merge partial user dict with defaults, enforce input caps, and prune expired seen hashes."""
    user = get_default_user()
    if not isinstance(data, dict):
        return user

    if isinstance(data.get("name"), str) and data["name"].strip():
        user["name"] = data["name"].strip()[:MAX_NAME_LENGTH]
    if isinstance(data.get("place"), str) and data["place"].strip():
        user["place"] = data["place"].strip()[:60]
    if isinstance(data.get("lat"), (int, float)):
        user["lat"] = float(data["lat"])
    if isinstance(data.get("lon"), (int, float)):
        user["lon"] = float(data["lon"])
    if isinstance(data.get("interests"), list):
        cleaned = [
            str(x).strip()[:MAX_INTEREST_LENGTH]
            for x in data["interests"]
            if str(x).strip()
        ][:MAX_INTERESTS_COUNT]
        if cleaned:
            user["interests"] = cleaned
    if data.get("tone") in ("concise", "detailed"):
        user["tone"] = data["tone"]
    if data.get("mode") in ("morning", "ondemand", "both"):
        user["mode"] = data["mode"]
    if isinstance(data.get("paused"), bool):
        user["paused"] = data["paused"]

    user["seen"] = prune_seen(data.get("seen"))

    lb = data.get("last_brief")
    if isinstance(lb, dict) and isinstance(lb.get("ts"), (int, float)) and isinstance(lb.get("html"), str):
        user["last_brief"] = {"ts": int(lb["ts"]), "html": lb["html"]}
    else:
        user["last_brief"] = None

    if data.get("pending_step") in (None, "name", "place", "interests"):
        user["pending_step"] = data.get("pending_step")

    return user


def _gist_creds() -> tuple[str, str]:
    return (
        os.getenv("GIST_ID", "").strip(),
        os.getenv("GIST_TOKEN", "").strip(),
    )


def _gist_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def read_gist_state(timeout: int = 10) -> tuple[dict[str, Any], bool]:
    """Read users.json from the private GitHub Gist. Returns (state_dict, gist_ok)."""
    gist_id, token = _gist_creds()
    if not gist_id or not token:
        return {}, False

    try:
        resp = requests.get(
            GIST_API_URL.format(gist_id=gist_id),
            headers=_gist_headers(token),
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        files = payload.get("files") or {}
        file_obj = files.get(GIST_FILENAME)
        if not isinstance(file_obj, dict):
            return {}, True
        content = file_obj.get("content") or "{}"
        parsed = json.loads(content)
        return (parsed if isinstance(parsed, dict) else {}), True
    except Exception:
        return {}, False


def write_gist_state(state: dict[str, Any], timeout: int = 10) -> bool:
    """Write users.json to the private GitHub Gist."""
    gist_id, token = _gist_creds()
    if not gist_id or not token:
        return False

    try:
        resp = requests.patch(
            GIST_API_URL.format(gist_id=gist_id),
            headers=_gist_headers(token),
            json={
                "files": {
                    GIST_FILENAME: {
                        "content": json.dumps(state, indent=2, ensure_ascii=False),
                    }
                }
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return True
    except Exception:
        return False


def begin_state_batch() -> None:
    """Load Gist state once for a batch of updates in --listen."""
    global _batch_state, _batch_ok, _batch_dirty
    state, ok = read_gist_state()
    _batch_state = state
    _batch_ok = ok
    _batch_dirty = False


def flush_state_batch() -> None:
    """Write dirty batch state back to Gist and clear the batch cache."""
    global _batch_state, _batch_ok, _batch_dirty
    try:
        if _batch_state is not None and _batch_ok and _batch_dirty:
            write_gist_state(_batch_state)
    finally:
        _batch_state = None
        _batch_ok = False
        _batch_dirty = False


def _get_state() -> tuple[dict[str, Any], bool]:
    if _batch_state is not None:
        return _batch_state, _batch_ok
    return read_gist_state()


def merge_user_state(
    fresh_state: dict[str, Any],
    chat_id: str,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Merge only the target user's changed fields into fresh_state without clobbering others."""
    merged = dict(fresh_state)
    existing = merged.get(chat_id)
    base_user = normalize_user(existing if isinstance(existing, dict) else {})
    for k, v in updates.items():
        if k == "seen" and isinstance(v, dict):
            combined_seen = dict(base_user.get("seen") or {})
            combined_seen.update(v)
            base_user["seen"] = prune_seen(combined_seen)
        else:
            base_user[k] = v
    merged[chat_id] = normalize_user(base_user)
    return merged


def merge_and_save_user(chat_id: str | int, updates: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Re-read the gist (or use batch cache), merge only this user's fields, and write back."""
    global _batch_state, _batch_dirty
    cid = str(chat_id).strip()
    fresh_state, ok = _get_state()
    if not ok:
        return normalize_user(updates), False

    merged = merge_user_state(fresh_state, cid, updates)
    if _batch_state is not None:
        _batch_state = merged
        _batch_dirty = True
        return merged[cid], True

    saved = write_gist_state(merged)
    return merged[cid], saved


def list_registered_users() -> tuple[dict[str, dict[str, Any]], bool]:
    """Return all registered users from Gist, or fallback to single default user from env."""
    state, ok = read_gist_state()
    if ok:
        users: dict[str, dict[str, Any]] = {}
        for k, v in state.items():
            if k == "_meta" or not isinstance(v, dict):
                continue
            users[str(k)] = normalize_user(v)
        if users:
            return users, True
        fallback_cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if fallback_cid:
            return {fallback_cid: get_default_user()}, True
        return {}, True

    fallback_cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if fallback_cid:
        return {fallback_cid: get_default_user()}, False
    return {}, False


def count_users(state: dict[str, Any]) -> int:
    """Count registered chat_ids in state (excluding _meta)."""
    return sum(1 for k, v in state.items() if k != "_meta" and isinstance(v, dict))


def get_user(chat_id: str | int) -> dict[str, Any] | None:
    """Fetch a registered user by chat_id (or None if not registered)."""
    cid = str(chat_id).strip()
    state, ok = _get_state()
    if ok:
        raw = state.get(cid)
        return normalize_user(raw) if isinstance(raw, dict) else None

    fallback_cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if fallback_cid and cid == fallback_cid:
        return get_default_user()
    return None


def register_user(chat_id: str | int) -> tuple[dict[str, Any] | None, str]:
    """Register a new user if under MAX_USERS. Returns (user_or_none, status)."""
    global _batch_state, _batch_dirty
    cid = str(chat_id).strip()
    fresh_state, ok = _get_state()
    if not ok:
        return None, "gist_unavailable"

    if cid in fresh_state and isinstance(fresh_state[cid], dict):
        return normalize_user(fresh_state[cid]), "existing"

    if count_users(fresh_state) >= get_max_users():
        return None, "max_users_reached"

    new_user = get_default_user()
    new_user["pending_step"] = "name"
    updated_state = dict(fresh_state)
    updated_state[cid] = new_user

    if _batch_state is not None:
        _batch_state = updated_state
        _batch_dirty = True
        return new_user, "created"

    if write_gist_state(updated_state):
        return new_user, "created"
    return None, "write_failed"


def claim_daily_ist(ist_date_str: str) -> bool:
    """Claim today's IST date in _meta before sending so daily & catch-up never duplicate."""
    fresh_state, ok = read_gist_state()
    if not ok:
        return True
    meta = dict(fresh_state.get("_meta") or {})
    if meta.get("last_daily_ist_date") == ist_date_str:
        return False
    meta["last_daily_ist_date"] = ist_date_str
    fresh_state["_meta"] = meta
    write_gist_state(fresh_state)
    return True


def record_source_health_batch(
    source_status: dict[str, bool],
    groq_status: dict[str, Any] | None = None,
) -> list[str]:
    """Update _meta.health and _meta.groq, returning sources hitting 3-day failure streak."""
    global _batch_state, _batch_dirty
    if not source_status and not groq_status:
        return []

    fresh_state, ok = _get_state()
    if not ok:
        return []

    updated = dict(fresh_state)
    meta = dict(updated.get("_meta") or {})
    health_map = dict(meta.get("health") or {})
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    alerts: list[str] = []

    for src, src_ok in source_status.items():
        info = dict(health_map.get(src) or {"last_ok": None, "consecutive_failures": 0, "alerted": False})
        if src_ok:
            info["last_ok"] = now_iso
            info["consecutive_failures"] = 0
            info["alerted"] = False
        else:
            info["consecutive_failures"] = int(info.get("consecutive_failures") or 0) + 1
            if info["consecutive_failures"] >= 3 and not info.get("alerted"):
                alerts.append(src)
                info["alerted"] = True
        health_map[src] = info

    meta["health"] = health_map
    if groq_status is not None:
        meta["groq"] = {**groq_status, "updated_at": now_iso}

    updated["_meta"] = meta
    if _batch_state is not None:
        _batch_state = updated
        _batch_dirty = True
    else:
        write_gist_state(updated)
    return alerts


def get_system_status() -> dict[str, Any]:
    """Read _meta.health and _meta.groq from Gist for /status."""
    fresh_state, ok = _get_state()
    if not ok:
        return {"gist_ok": False, "health": {}, "groq": {}}
    meta = fresh_state.get("_meta") or {}
    return {
        "gist_ok": True,
        "health": meta.get("health") or {},
        "groq": meta.get("groq") or {},
        "last_daily_ist_date": meta.get("last_daily_ist_date"),
    }
