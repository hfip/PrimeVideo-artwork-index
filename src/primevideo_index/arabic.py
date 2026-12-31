from __future__ import annotations

import hashlib
from typing import Any

from primevideo_index.state import utc_now
from primevideo_index.textutil import arabic_or_none, has_arabic


def shard_for_title(title_id: str, shard_count: int) -> int:
    digest = hashlib.sha256(str(title_id).encode("utf-8")).hexdigest()
    return int(digest, 16) % max(1, int(shard_count))


def needs_arabic_enrichment(record: dict[str, Any], *, recheck: bool = False) -> bool:
    if recheck:
        return True
    return not record.get("arabic_checked_at")


def sanitize_arabic_fields(record: dict[str, Any]) -> dict[str, Any]:
    """Drop English text that was copied into Arabic fields."""
    cleaned = dict(record)
    cleaned["title_ar"] = arabic_or_none(cleaned.get("title_ar"))
    cleaned["description_ar"] = arabic_or_none(cleaned.get("description_ar"))
    genres = []
    for genre in cleaned.get("genres") or []:
        if not isinstance(genre, dict):
            continue
        item = dict(genre)
        if item.get("title_ar") and not has_arabic(item.get("title_ar")):
            item["title_en"] = item.get("title_en") or item.get("title_ar")
            item["title_ar"] = None
        else:
            item["title_ar"] = arabic_or_none(item.get("title_ar"))
        genres.append(item)
    cleaned["genres"] = genres
    seasons = []
    for season in cleaned.get("seasons") or []:
        if not isinstance(season, dict):
            continue
        season_row = dict(season)
        season_row["title_ar"] = arabic_or_none(season_row.get("title_ar"))
        episodes = []
        for episode in season_row.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            episode_row = dict(episode)
            episode_row["title_ar"] = arabic_or_none(episode_row.get("title_ar"))
            episode_row["description_ar"] = arabic_or_none(episode_row.get("description_ar"))
            episodes.append(episode_row)
        season_row["episodes"] = episodes
        seasons.append(season_row)
    cleaned["seasons"] = seasons
    return cleaned


def apply_arabic_detail(record: dict[str, Any], detail: dict[str, Any] | None) -> dict[str, Any]:
    """Overlay real Arabic metadata. English fallbacks never replace Arabic fields."""
    updated = sanitize_arabic_fields(record)
    if not detail:
        return updated
    title = detail.get("parent_title") if record.get("type") != "MOVIE" else None
    title_ar = arabic_or_none(title) or arabic_or_none(detail.get("title"))
    if title_ar:
        updated["title_ar"] = title_ar
    synopsis = arabic_or_none(detail.get("synopsis"))
    if synopsis:
        updated["description_ar"] = synopsis
    incoming = {
        str(item.get("id") or ""): item
        for item in detail.get("genres") or []
        if isinstance(item, dict) and item.get("id")
    }
    genres = []
    seen: set[str] = set()
    for genre in updated.get("genres") or []:
        item = dict(genre)
        genre_id = str(item.get("id") or "")
        match = incoming.get(genre_id)
        if match and has_arabic(match.get("title_ar")):
            item["title_ar"] = match.get("title_ar")
        genres.append(item)
        if genre_id:
            seen.add(genre_id)
    for genre_id, match in incoming.items():
        if genre_id in seen:
            continue
        genres.append(
            {
                "id": match.get("id"),
                "title_ar": arabic_or_none(match.get("title_ar")),
                "title_en": match.get("title_en"),
            }
        )
    updated["genres"] = genres
    updated["arabic_checked_at"] = utc_now()
    updated["last_seen"] = updated.get("last_seen") or utc_now()
    return updated
