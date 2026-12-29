from __future__ import annotations

import json
import urllib.request
from typing import Any
from urllib.parse import urlparse

from primevideo_index.config import USER_AGENT
from primevideo_index.state import utc_now
from primevideo_index.textutil import extract_detail_id

SEED_INDEX_URL = (
    "https://raw.githubusercontent.com/Abu3safeer/arabic-streaming-metadata/main/data/AMZN/index.json"
)
SEED_SOURCE_NAME = "public-id-list"


class SeedImportError(RuntimeError):
    pass


def _public_id(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text or text.startswith("amzn1.") or not text.isalnum():
        return None
    if 10 <= len(text) <= 32:
        return text
    return None


def extract_seed_ids(payload: Any) -> list[str]:
    """Return compact Prime Video ids only. Other source fields are ignored."""
    rows: list[Any]
    if isinstance(payload, dict):
        rows = payload.get("titles") if isinstance(payload.get("titles"), list) else []
    elif isinstance(payload, list):
        rows = payload
    else:
        rows = []
    found: list[str] = []
    seen: set[str] = set()
    for row in rows:
        candidate = None
        if isinstance(row, str):
            candidate = _public_id(row) or extract_detail_id(row)
        elif isinstance(row, dict):
            candidate = _public_id(row.get("id") if isinstance(row.get("id"), str) else None)
            if not candidate and isinstance(row.get("url"), str):
                candidate = _public_id(extract_detail_id(row.get("url")))
        if candidate and candidate not in seen:
            seen.add(candidate)
            found.append(candidate)
    return found


def fetch_seed_payload(url: str = SEED_INDEX_URL, timeout: float = 60.0) -> Any:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        raise SeedImportError(f"Unable to fetch seed id list: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SeedImportError(f"Seed id list is not valid JSON: {exc}") from exc


def import_seed_ids(state: dict[str, Any], seed_ids: list[str], *, source_url: str = SEED_INDEX_URL) -> dict[str, Any]:
    """Prepend unseen seed ids to the crawl frontier. Does not store source metadata."""
    resolved = state.get("resolved_ids") or {}
    known_titles = set(state.get("titles") or {})
    pending = [str(x) for x in state.get("pending_index_ids") or []]
    pending_set = set(pending)
    added: list[str] = []
    for seed_id in seed_ids:
        if seed_id in pending_set or seed_id in known_titles or resolved.get(seed_id):
            continue
        added.append(seed_id)
        pending_set.add(seed_id)
    state["pending_index_ids"] = added + [pid for pid in pending if pid not in set(added)]
    state["seed_ids"] = list(seed_ids)
    state["seed_source"] = {
        "name": SEED_SOURCE_NAME,
        "url": source_url,
        "host": urlparse(source_url).netloc,
        "imported_at": utc_now(),
        "seed_count": len(seed_ids),
        "added_to_frontier": len(added),
        "already_known": len(seed_ids) - len(added),
    }
    state["discovery_complete"] = False
    return {
        "seed_count": len(seed_ids),
        "added": len(added),
        "pending_index": len(state["pending_index_ids"]),
        "seed_source": state["seed_source"],
    }
