from __future__ import annotations

from typing import Any

from primevideo_index.textutil import arabic_or_none, has_arabic


def title_stamp(record: dict[str, Any]) -> str:
    return str(
        record.get("last_seen")
        or record.get("fetched_at")
        or record.get("updated_at")
        or record.get("first_seen")
        or ""
    )


def _earliest_stamp(*values: Any) -> str | None:
    stamps = [str(value) for value in values if value]
    return min(stamps) if stamps else None


def _merge_artwork(winner: dict[str, Any], loser: dict[str, Any]) -> dict[str, Any]:
    merged = dict(loser or {})
    for key, value in (winner or {}).items():
        if value not in (None, "", [], {}):
            merged[key] = value
        elif key not in merged:
            merged[key] = value
    return merged


def _merge_episode(winner: dict[str, Any], loser: dict[str, Any]) -> dict[str, Any]:
    merged = dict(loser)
    for key, value in winner.items():
        if value not in (None, "", [], {}):
            merged[key] = value
    first_seen = _earliest_stamp(winner.get("first_seen"), loser.get("first_seen"))
    if first_seen:
        merged["first_seen"] = first_seen
    return merged


def _merge_season(winner: dict[str, Any], loser: dict[str, Any]) -> dict[str, Any]:
    winner_episodes = [item for item in (winner.get("episodes") or []) if isinstance(item, dict)]
    loser_episodes = [item for item in (loser.get("episodes") or []) if isinstance(item, dict)]
    episodes: dict[str, dict[str, Any]] = {}
    for episode in loser_episodes:
        episode_id = str(episode.get("id") or "")
        if episode_id:
            episodes[episode_id] = episode
    for episode in winner_episodes:
        episode_id = str(episode.get("id") or "")
        if not episode_id:
            continue
        current = episodes.get(episode_id)
        episodes[episode_id] = _merge_episode(episode, current) if current else episode
    merged = dict(loser)
    for key, value in winner.items():
        if key == "episodes":
            continue
        if value not in (None, "", [], {}):
            merged[key] = value
    merged["episodes"] = list(episodes.values()) or winner_episodes or loser_episodes
    merged["episode_count"] = max(
        int(winner.get("episode_count") or 0),
        int(loser.get("episode_count") or 0),
        len(merged["episodes"]),
    )
    if len(winner_episodes) >= len(loser_episodes):
        merged["episodes_partial"] = bool(winner.get("episodes_partial"))
    else:
        merged["episodes_partial"] = bool(loser.get("episodes_partial"))
    return merged


def merge_title_record(
    existing: dict[str, Any] | None,
    incoming: dict[str, Any],
) -> dict[str, Any]:
    """Keep the newer title record and fill gaps from the older one.

    Shard snapshots can be older than records restored from data-latest. An older
    incoming record must not replace a newer restored title. Equal timestamps keep
    the existing record.
    """
    if not existing:
        return dict(incoming)
    incoming_stamp = title_stamp(incoming)
    existing_stamp = title_stamp(existing)
    if incoming_stamp > existing_stamp:
        winner, loser = incoming, existing
    else:
        winner, loser = existing, incoming
    merged = dict(winner)
    merged["artwork"] = _merge_artwork(winner.get("artwork") or {}, loser.get("artwork") or {})
    seasons: dict[str, dict[str, Any]] = {}
    for season in loser.get("seasons") or []:
        if isinstance(season, dict) and season.get("id"):
            seasons[str(season["id"])] = season
    for season in winner.get("seasons") or []:
        if not isinstance(season, dict) or not season.get("id"):
            continue
        season_id = str(season["id"])
        current = seasons.get(season_id)
        seasons[season_id] = _merge_season(season, current) if current else season
    if seasons or winner.get("seasons") or loser.get("seasons"):
        merged["seasons"] = list(seasons.values())
    listing_ids: list[str] = []
    for value in [*(winner.get("listing_ids") or []), *(loser.get("listing_ids") or [])]:
        text = str(value)
        if text and text not in listing_ids:
            listing_ids.append(text)
    if listing_ids:
        merged["listing_ids"] = listing_ids
    first_seen = _earliest_stamp(winner.get("first_seen"), loser.get("first_seen"))
    if first_seen:
        merged["first_seen"] = first_seen
    if winner.get("last_seen") or loser.get("last_seen"):
        merged["last_seen"] = max(str(winner.get("last_seen") or ""), str(loser.get("last_seen") or ""))
    merged["title_ar"] = arabic_or_none(winner.get("title_ar")) or arabic_or_none(loser.get("title_ar"))
    merged["description_ar"] = arabic_or_none(winner.get("description_ar")) or arabic_or_none(loser.get("description_ar"))
    merged["genres"] = _merge_arabic_genres(winner.get("genres") or [], loser.get("genres") or [])
    if winner.get("arabic_checked_at") or loser.get("arabic_checked_at"):
        merged["arabic_checked_at"] = max(
            str(winner.get("arabic_checked_at") or ""),
            str(loser.get("arabic_checked_at") or ""),
        )
    return merged


def _merge_arabic_genres(winner: list[Any], loser: list[Any]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for item in list(loser) + list(winner):
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or item.get("title_en") or item.get("title_ar") or "")
        current = by_id.get(key) or {"id": item.get("id"), "title_ar": None, "title_en": None}
        if has_arabic(item.get("title_ar")):
            current["title_ar"] = item.get("title_ar")
        if item.get("title_en"):
            current["title_en"] = item.get("title_en")
        elif item.get("title_ar") and not has_arabic(item.get("title_ar")) and not current.get("title_en"):
            current["title_en"] = item.get("title_ar")
        by_id[key] = current
    return list(by_id.values())


def newest_wins(
    base: dict[str, dict[str, Any]],
    incoming: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    merged = dict(base)
    for title_id, record in incoming.items():
        merged[title_id] = merge_title_record(merged.get(title_id), record)
    return merged
