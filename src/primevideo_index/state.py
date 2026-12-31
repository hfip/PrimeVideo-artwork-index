from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from primevideo_index.config import GAP_RETRY_DAYS, UNAVAILABLE_RETRY_DAYS


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def empty_state() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": None,
        "fingerprint": None,
        "discovery_complete": False,
        "observed_region": None,
        "observed_rating_country": None,
        "listing_ids": [],
        "pending_index_ids": [],
        "resolved_ids": {},
        "titles": {},
        "unavailable_ids": [],
        "unavailable_reasons": {},
        "first_seen": {},
        "recent": [],
        "gap_attempts": {},
        "unavailable_attempts": {},
        "listing_artwork": {},
        "pending_listing_urls": [],
        "visited_listing_urls": [],
        "listing_discovery_complete": False,
        "bfs_rounds": [],
        "last_round_new_ids": None,
        "listing_pages_since_new": 0,
        "listing_saturated": False,
        "seed_source": {},
        "seed_results": {},
        "seed_ids": [],
    }


class StateError(ValueError):
    """Raised when an existing crawl state file cannot be parsed."""


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return empty_state()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StateError(f"Unable to read crawl state {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StateError(f"Corrupt crawl state {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise StateError(f"Corrupt crawl state {path}: expected a JSON object")
    state = empty_state()
    state.update(data)
    for key in (
        "listing_ids",
        "pending_index_ids",
        "unavailable_ids",
        "recent",
        "pending_listing_urls",
        "visited_listing_urls",
        "bfs_rounds",
        "seed_ids",
    ):
        if not isinstance(state.get(key), list):
            state[key] = []
    for key in (
        "resolved_ids",
        "titles",
        "first_seen",
        "unavailable_reasons",
        "gap_attempts",
        "unavailable_attempts",
        "listing_artwork",
        "seed_source",
        "seed_results",
    ):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    return state


def listing_url_key(url: str) -> str:
    """Stable short key for a visited listing URL."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]


def compact_state(state: dict[str, Any]) -> dict[str, Any]:
    compacted = {key: value for key, value in state.items() if not str(key).startswith("_")}
    compacted["listing_ids"] = sorted({str(x) for x in state.get("listing_ids") or []})
    compacted["pending_index_ids"] = [str(x) for x in state.get("pending_index_ids") or []]
    episode_ids = {str(x) for x in state.get("_episode_ids") or []}
    compacted["resolved_ids"] = {
        str(k): str(v) if v else ""
        for k, v in (state.get("resolved_ids") or {}).items()
        if str(k) not in episode_ids
    }
    titles = {}
    for key, meta in (state.get("titles") or {}).items():
        if not isinstance(meta, dict):
            continue
        titles[str(key)] = {
            "id": meta.get("id"),
            "type": meta.get("type"),
            "title": meta.get("title"),
            "listing_ids": [str(x) for x in meta.get("listing_ids") or []],
            "indexed": bool(meta.get("indexed")),
        }
    compacted["titles"] = titles
    compacted["recent"] = list(state.get("recent") or [])[:250]
    compacted["unavailable_reasons"] = {
        str(k): str(v) for k, v in (state.get("unavailable_reasons") or {}).items() if v
    }
    compacted["unavailable_ids"] = sorted({str(x) for x in state.get("unavailable_ids") or []})
    compacted["gap_attempts"] = {
        str(k): str(v) for k, v in (state.get("gap_attempts") or {}).items() if v
    }
    compacted["unavailable_attempts"] = {
        str(k): str(v) for k, v in (state.get("unavailable_attempts") or {}).items() if v
    }
    artwork = {}
    for key, value in (state.get("listing_artwork") or {}).items():
        if isinstance(value, dict):
            artwork[str(key)] = {
                "poster": value.get("poster"),
                "logo": value.get("logo"),
                "backdrop": value.get("backdrop"),
                "title_ar": value.get("title_ar"),
                "title_en": value.get("title_en"),
            }
    compacted["listing_artwork"] = artwork
    compacted["pending_listing_urls"] = [str(x) for x in state.get("pending_listing_urls") or []]
    compacted["visited_listing_urls"] = sorted(
        {
            listing_url_key(str(x)) if str(x).startswith("http") else str(x)
            for x in state.get("visited_listing_urls") or []
        }
    )
    compacted["listing_discovery_complete"] = bool(state.get("listing_discovery_complete"))
    compacted["bfs_rounds"] = list(state.get("bfs_rounds") or [])[-40:]
    compacted["seed_source"] = dict(state.get("seed_source") or {})
    compacted["seed_results"] = dict(state.get("seed_results") or {})
    compacted["seed_ids"] = [str(x) for x in state.get("seed_ids") or []]
    compacted["first_seen"] = {
        str(key): str(value)
        for key, value in (state.get("first_seen") or {}).items()
        if value
    }
    return compacted


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = compact_state(state)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    # Keep live nested containers attached. Replacing them would detach callers
    # that still hold references such as state["titles"] or state["resolved_ids"].
    for key, value in payload.items():
        current = state.get(key)
        if current is value:
            continue
        if isinstance(current, dict) and isinstance(value, dict):
            current.clear()
            current.update(value)
        elif isinstance(current, list) and isinstance(value, list):
            current[:] = value
        else:
            state[key] = value


def rebuild_first_seen(state: dict[str, Any], titles: list[dict[str, Any]]) -> dict[str, str]:
    """Restore first_seen from title records without moving an earlier stamp later."""
    first_seen = {
        str(key): str(value)
        for key, value in (state.get("first_seen") or {}).items()
        if value
    }
    for title in titles:
        title_id = str(title.get("id") or "")
        stamp = title.get("first_seen")
        if not title_id or not stamp:
            continue
        current = first_seen.get(title_id)
        if not current or str(stamp) < current:
            first_seen[title_id] = str(stamp)
        if not title.get("first_seen") or str(title.get("first_seen")) > first_seen[title_id]:
            title["first_seen"] = first_seen[title_id]
    state["first_seen"] = first_seen
    return first_seen


def episode_fingerprint_hash(title: dict[str, Any]) -> str:
    rows: list[dict[str, Any]] = []
    for season in title.get("seasons") or []:
        if not isinstance(season, dict):
            continue
        for episode in season.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            rows.append(
                {
                    "id": episode.get("id"),
                    "season_number": episode.get("season_number") or season.get("season_number"),
                    "number": episode.get("number"),
                    "title_ar": episode.get("title_ar"),
                    "title_en": episode.get("title_en"),
                    "thumbnail": episode.get("thumbnail"),
                    "available": episode.get("available"),
                }
            )
    rows.sort(key=lambda row: (str(row.get("season_number") or ""), str(row.get("number") or ""), str(row.get("id") or "")))
    blob = json.dumps(rows, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def title_fingerprint_row(title: dict[str, Any]) -> dict[str, Any]:
    art = title.get("artwork") or {}
    return {
        "id": title.get("id"),
        "type": title.get("type"),
        "title_ar": title.get("title_ar"),
        "title_en": title.get("title_en"),
        "description_ar": title.get("description_ar"),
        "description_en": title.get("description_en"),
        "year": title.get("year"),
        "available": title.get("available"),
        "poster": art.get("poster") or title.get("poster"),
        "logo": art.get("logo") or title.get("logo"),
        "backdrop": art.get("backdrop") or title.get("backdrop"),
        "season_count": title.get("season_count"),
        "episode_count": title.get("episode_count"),
        "episode_hash": episode_fingerprint_hash(title),
    }


def content_fingerprint(titles: list[dict[str, Any]]) -> str:
    rows = [title_fingerprint_row(item) for item in titles]
    rows.sort(key=lambda row: str(row.get("id") or ""))
    blob = json.dumps(rows, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def mark_first_seen(state: dict[str, Any], title_id: str, when: str | None = None) -> str:
    key = str(title_id)
    if key not in state["first_seen"]:
        state["first_seen"][key] = when or utc_now()
    return state["first_seen"][key]


def push_recent(state: dict[str, Any], event: dict[str, Any], limit: int = 250) -> None:
    recent = list(state.get("recent") or [])
    recent.insert(0, event)
    state["recent"] = recent[:limit]


def parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def gap_retry_due(
    state: dict[str, Any],
    title_id: str,
    *,
    now: str | None = None,
    days: int = GAP_RETRY_DAYS,
) -> bool:
    last = (state.get("gap_attempts") or {}).get(str(title_id))
    previous = parse_utc(last if isinstance(last, str) else None)
    if previous is None:
        return True
    current = parse_utc(now) or datetime.now(timezone.utc)
    return current - previous >= timedelta(days=days)


def mark_gap_attempt(state: dict[str, Any], title_id: str, when: str | None = None) -> None:
    attempts = state.setdefault("gap_attempts", {})
    attempts[str(title_id)] = when or utc_now()


def clear_gap_attempt(state: dict[str, Any], title_id: str) -> None:
    attempts = state.get("gap_attempts")
    if isinstance(attempts, dict):
        attempts.pop(str(title_id), None)


def unavailable_retry_due(
    state: dict[str, Any],
    listing_id: str,
    *,
    now: str | None = None,
    days: int = UNAVAILABLE_RETRY_DAYS,
) -> bool:
    last = (state.get("unavailable_attempts") or {}).get(str(listing_id))
    previous = parse_utc(last if isinstance(last, str) else None)
    if previous is None:
        return True
    current = parse_utc(now) or datetime.now(timezone.utc)
    return current - previous >= timedelta(days=days)


def mark_listing_unavailable(state: dict[str, Any], listing_id: str, when: str | None = None) -> None:
    attempts = state.setdefault("unavailable_attempts", {})
    attempts[str(listing_id)] = when or utc_now()
    resolved = state.setdefault("resolved_ids", {})
    resolved[str(listing_id)] = ""


def queue_title_refresh(state: dict[str, Any], listing_id: str) -> None:
    pending = [str(x) for x in state.get("pending_index_ids") or []]
    if listing_id not in pending:
        pending.append(str(listing_id))
        state["pending_index_ids"] = pending


def snapshot_state(state: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(state)
