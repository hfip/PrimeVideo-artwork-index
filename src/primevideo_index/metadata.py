from __future__ import annotations

import re
from typing import Any

from primevideo_index.artwork import extract_detail_images, merge_artwork
from primevideo_index.hydration import detail_states
from primevideo_index.textutil import (
    arabic_or_none,
    clean_text,
    extract_detail_id,
    has_arabic,
    primevideo_detail_url,
    strip_wrapping_quotes,
    year_from_date,
)

RUNTIME_RE = re.compile(
    r"(?:(\d+)\s*(?:h|hr|hrs|hour|hours|س))\s*(?:(\d+)\s*(?:m|min|mins|minute|minutes|د))?"
    r"|(?:(\d+)\s*(?:m|min|mins|minute|minutes|د))",
    re.I,
)
COUNT_RE = re.compile(r"(\d+)")


def _utc_now() -> str:
    from primevideo_index.state import utc_now

    return utc_now()


def runtime_to_seconds(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and value > 0:
        # Detail payloads sometimes store milliseconds or seconds.
        number = int(value)
        return number // 1000 if number > 20_000 else number
    text = clean_text(value)
    if not text:
        return None
    match = RUNTIME_RE.search(text)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or match.group(3) or 0)
    total = hours * 3600 + minutes * 60
    return total or None


def parse_count(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    text = clean_text(value)
    if not text:
        return None
    match = COUNT_RE.search(text)
    return int(match.group(1)) if match else None


def _header_record(state: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    detail = state.get("detail") if isinstance(state.get("detail"), dict) else {}
    header = detail.get("headerDetail") if isinstance(detail.get("headerDetail"), dict) else {}
    if not header:
        return None, {}
    gti, record = next(iter(header.items()))
    return str(gti), record if isinstance(record, dict) else {}


def _self_record(state: dict[str, Any], gti: str | None) -> dict[str, Any]:
    self_map = state.get("self") if isinstance(state.get("self"), dict) else {}
    if gti and isinstance(self_map.get(gti), dict):
        return self_map[gti]
    page_id = state.get("pageTitleId")
    if page_id and isinstance(self_map.get(page_id), dict):
        return self_map[page_id]
    for value in self_map.values():
        if isinstance(value, dict) and value.get("titleType") in {"movie", "season", "series"}:
            return value
    return {}


def _imdb_score(state: dict[str, Any], gti: str | None) -> float | None:
    imdb = state.get("imdb") if isinstance(state.get("imdb"), dict) else {}
    record = imdb.get(gti) if gti else None
    if not isinstance(record, dict):
        for value in imdb.values():
            if isinstance(value, dict) and value.get("score") is not None:
                record = value
                break
    if not isinstance(record, dict):
        return None
    try:
        return float(record.get("score"))
    except (TypeError, ValueError):
        return None


def _genres(record: dict[str, Any], language: str) -> list[dict[str, Any]]:
    genres = []
    for item in record.get("genres") or []:
        if not isinstance(item, dict):
            continue
        text = clean_text(item.get("text") or "")
        genres.append(
            {
                "id": item.get("id"),
                "title_ar": arabic_or_none(text) if language == "ar" else None,
                "title_en": text if language == "en" else None,
            }
        )
    return genres


def _people(record: dict[str, Any], language: str) -> list[dict[str, Any]]:
    contributors = record.get("contributors") if isinstance(record.get("contributors"), dict) else {}
    role_map = {
        "cast": "cast",
        "directors": "director",
        "producers": "producer",
        "writers": "writer",
        "starring": "cast",
    }
    people: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for key, role in role_map.items():
        for item in contributors.get(key) or []:
            name = clean_text(item.get("name") if isinstance(item, dict) else item)
            if not name:
                continue
            marker = (name.lower(), role)
            if marker in seen:
                continue
            seen.add(marker)
            person_id = None
            if isinstance(item, dict):
                person_id = extract_detail_id(item.get("searchLink")) or None
                link = item.get("searchLink") or ""
                gti_match = re.search(r"(amzn1\.dv\.gti\.[0-9a-fA-F-]+)", str(link))
                if gti_match:
                    person_id = gti_match.group(1)
            people.append(
                {
                    "id": person_id,
                    "name_ar": name if language == "ar" else None,
                    "name_en": name if language == "en" else None,
                    "role": role,
                }
            )
    return people


def parse_season_selector(state: dict[str, Any]) -> list[dict[str, Any]]:
    seasons = state.get("seasons") if isinstance(state.get("seasons"), dict) else {}
    rows: list[dict[str, Any]] = []
    for value in seasons.values():
        items = value if isinstance(value, list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            compact = extract_detail_id(item.get("seasonLink"))
            rows.append(
                {
                    "gti": item.get("seasonId"),
                    "compact_id": compact,
                    "season_number": item.get("sequenceNumber"),
                    "title": clean_text(item.get("displayName") or ""),
                    "selected": bool(item.get("isSelected")),
                    "url": item.get("seasonLink"),
                }
            )
    rows.sort(key=lambda row: int(row.get("season_number") or 0))
    return rows


def parse_episodes(
    btf_state: dict[str, Any],
    *,
    language: str,
    season_id: str,
    season_number: str,
    show_id: str,
) -> list[dict[str, Any]]:
    detail = btf_state.get("detail") if isinstance(btf_state.get("detail"), dict) else {}
    inner = detail.get("detail") if isinstance(detail.get("detail"), dict) else {}
    self_map = btf_state.get("self") if isinstance(btf_state.get("self"), dict) else {}
    episodes: list[dict[str, Any]] = []
    for gti, record in inner.items():
        if not isinstance(record, dict):
            continue
        if clean_text(record.get("titleType") or "").lower() not in {"episode", ""}:
            if record.get("episodeNumber") is None:
                continue
        self_row = self_map.get(gti) if isinstance(self_map.get(gti), dict) else {}
        compact = self_row.get("compactGTI") or extract_detail_id(self_row.get("link"))
        images = extract_detail_images(record.get("images") if isinstance(record.get("images"), dict) else {})
        number = record.get("episodeNumber")
        title = clean_text(record.get("title") or "")
        episodes.append(
            {
                "id": compact or str(gti),
                "gti": str(gti),
                "show_id": show_id,
                "season_id": season_id,
                "season_number": str(season_number),
                "number": int(number) if isinstance(number, int) or str(number).isdigit() else None,
                "title_ar": arabic_or_none(title) if language == "ar" else None,
                "title_en": title if language == "en" and title else None,
                "description_ar": arabic_or_none(record.get("synopsis")) if language == "ar" else None,
                "description_en": clean_text(record.get("synopsis") or "") or None if language == "en" else None,
                "duration": record.get("duration")
                if isinstance(record.get("duration"), int)
                else runtime_to_seconds(record.get("runtime") or record.get("duration")),
                "thumbnail": images.get("packshot") or images.get("covershot") or images.get("thumbnail"),
                "available": True,
                "release_date": clean_text(record.get("releaseDate") or "") or None,
                "url": primevideo_detail_url(compact, language="ar") if compact else None,
            }
        )
    episodes.sort(key=lambda item: (item.get("number") is None, item.get("number") or 0, item.get("id") or ""))
    return episodes


def parse_detail_page(payload: dict[str, Any], *, language: str) -> dict[str, Any]:
    atf_state, btf_state = detail_states(payload)
    gti, header = _header_record(atf_state)
    self_row = _self_record(atf_state, gti)
    compact = clean_text(self_row.get("compactGTI") or "") or None
    title_type = clean_text(header.get("titleType") or self_row.get("titleType") or "").lower()
    entity_type = clean_text(header.get("entityType") or "")
    metadata_map = atf_state.get("metadata") if isinstance(atf_state.get("metadata"), dict) else {}
    metadata = metadata_map.get(gti) if gti and isinstance(metadata_map.get(gti), dict) else {}
    images = extract_detail_images(header.get("images") if isinstance(header.get("images"), dict) else {})
    seasons = parse_season_selector(atf_state)
    episode_total = parse_count((metadata or {}).get("episodeCount"))
    if episode_total is None:
        episode_list = btf_state.get("episodeList") if isinstance(btf_state.get("episodeList"), dict) else {}
        episode_total = parse_count(episode_list.get("totalCardSize"))
    catalog_type = "MOVIE" if title_type == "movie" or entity_type.lower() == "movie" else "SERIES"
    if entity_type.lower() in {"event", "sport"}:
        catalog_type = "PROGRAM"
    return {
        "gti": gti,
        "compact_id": compact,
        "asins": list(self_row.get("asins") or []),
        "title_type": title_type,
        "entity_type": entity_type,
        "type": catalog_type,
        "title": strip_wrapping_quotes(header.get("title") or ""),
        "parent_title": strip_wrapping_quotes(header.get("parentTitle") or "") or None,
        "synopsis": clean_text(header.get("synopsis") or "") or None,
        "year": year_from_date(header.get("releaseYear") or header.get("releaseDate")),
        "release_date": clean_text(header.get("releaseDate") or "") or None,
        "runtime": header.get("runtime"),
        "duration": runtime_to_seconds(header.get("runtime")),
        "season_number": header.get("seasonNumber"),
        "genres": _genres(header, language),
        "people": _people(header, language),
        "studios": [clean_text(item) for item in (header.get("studios") or []) if clean_text(item)],
        "rating": (header.get("ratingBadge") or {}).get("displayText")
        if isinstance(header.get("ratingBadge"), dict)
        else None,
        "rating_country": (header.get("ratingBadge") or {}).get("countryCode")
        if isinstance(header.get("ratingBadge"), dict)
        else None,
        "imdb_score": _imdb_score(atf_state, gti) or _imdb_score(btf_state, gti),
        "images": images,
        "seasons": seasons,
        "episode_count": episode_total,
        "episodes": parse_episodes(
            btf_state,
            language=language,
            season_id=compact or (gti or ""),
            season_number=str(header.get("seasonNumber") or ""),
            show_id=compact or (gti or ""),
        )
        if catalog_type != "MOVIE"
        else [],
        "is_prime": bool(header.get("isPrime")),
        "language": language,
    }


def merge_genres(ar_genres: list[dict[str, Any]], en_genres: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for item in en_genres + ar_genres:
        key = str(item.get("id") or item.get("title_en") or item.get("title_ar") or "")
        current = by_id.get(key) or {"id": item.get("id"), "title_ar": None, "title_en": None}
        if item.get("title_ar"):
            current["title_ar"] = item.get("title_ar")
        if item.get("title_en"):
            current["title_en"] = item.get("title_en")
        by_id[key] = current
    return list(by_id.values())


def merge_people(ar_people: list[dict[str, Any]], en_people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    used_en: set[int] = set()
    for ar in ar_people:
        match_index = None
        for index, en in enumerate(en_people):
            if index in used_en:
                continue
            if ar.get("role") == en.get("role") and (
                (ar.get("id") and ar.get("id") == en.get("id"))
                or (ar.get("name_ar") and ar.get("name_ar") == en.get("name_en"))
            ):
                match_index = index
                break
        if match_index is None and len(merged) < len(en_people):
            # Fall back to positional pairing within the same role.
            for index, en in enumerate(en_people):
                if index not in used_en and en.get("role") == ar.get("role"):
                    match_index = index
                    break
        en = en_people[match_index] if match_index is not None else {}
        if match_index is not None:
            used_en.add(match_index)
        merged.append(
            {
                "id": ar.get("id") or en.get("id"),
                "name_ar": ar.get("name_ar") or en.get("name_en"),
                "name_en": en.get("name_en") or ar.get("name_ar"),
                "role": ar.get("role") or en.get("role") or "cast",
            }
        )
    for index, en in enumerate(en_people):
        if index in used_en:
            continue
        merged.append(
            {
                "id": en.get("id"),
                "name_ar": en.get("name_en"),
                "name_en": en.get("name_en"),
                "role": en.get("role") or "cast",
            }
        )
    return merged


def merge_episodes(ar_eps: list[dict[str, Any]], en_eps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {str(item.get("gti") or item.get("id")): dict(item) for item in en_eps}
    for item in ar_eps:
        key = str(item.get("gti") or item.get("id"))
        current = by_id.get(key) or dict(item)
        current["title_ar"] = arabic_or_none(item.get("title_ar")) or arabic_or_none(current.get("title_ar"))
        current["title_en"] = current.get("title_en") or item.get("title_en") or (
            item.get("title_ar") if not has_arabic(item.get("title_ar")) else None
        )
        current["description_ar"] = arabic_or_none(item.get("description_ar")) or arabic_or_none(current.get("description_ar"))
        current["description_en"] = current.get("description_en") or item.get("description_en")
        current["thumbnail"] = item.get("thumbnail") or current.get("thumbnail")
        current["duration"] = current.get("duration") or item.get("duration")
        current["id"] = item.get("id") or current.get("id")
        by_id[key] = current
    rows = list(by_id.values())
    for row in rows:
        row["title_ar"] = arabic_or_none(row.get("title_ar"))
        row["description_ar"] = arabic_or_none(row.get("description_ar"))
        if not row.get("title_en"):
            row["title_en"] = row.get("title_ar")
    rows.sort(key=lambda item: (item.get("number") is None, item.get("number") or 0, str(item.get("id") or "")))
    return rows


def canonical_series_id(season_rows: list[dict[str, Any]], fallback: str) -> str:
    for row in season_rows:
        if int(row.get("season_number") or 0) == 1 and row.get("compact_id"):
            return str(row["compact_id"])
    for row in season_rows:
        if row.get("compact_id"):
            return str(row["compact_id"])
    return fallback


def build_title_record(
    *,
    listing: dict[str, Any] | None,
    detail_ar: dict[str, Any] | None,
    detail_en: dict[str, Any] | None,
    season_pages: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    primary = detail_ar or detail_en
    if not primary:
        return None
    listing = listing or {}
    detail_ar = detail_ar or {}
    detail_en = detail_en or {}
    catalog_type = primary.get("type") or listing.get("type") or "SERIES"
    compact = primary.get("compact_id") or listing.get("listing_id")
    season_rows = primary.get("seasons") or (detail_en.get("seasons") or [])
    if catalog_type != "MOVIE":
        compact = canonical_series_id(season_rows, str(compact))
    title_ar = arabic_or_none(
        (detail_ar.get("parent_title") if catalog_type != "MOVIE" else None)
        or detail_ar.get("title")
        or listing.get("title_ar")
    )
    title_en = (
        (detail_en.get("parent_title") if catalog_type != "MOVIE" else None)
        or detail_en.get("title")
        or listing.get("title_en")
        or (detail_ar.get("title") if not has_arabic(detail_ar.get("title")) else None)
    )
    artwork = merge_artwork(
        listing_ar=listing.get("artwork_ar") or listing.get("artwork"),
        listing_en=listing.get("artwork_en"),
        detail_ar=detail_ar.get("images"),
        detail_en=detail_en.get("images"),
    )
    seasons: list[dict[str, Any]] = []
    episode_count = 0
    episodes_partial = False
    if catalog_type != "MOVIE":
        pages = season_pages or [{"ar": detail_ar, "en": detail_en}]
        pages_by_number: dict[int, dict[str, Any]] = {}
        for page in pages:
            src = page.get("ar") or page.get("en") or {}
            number = int(src.get("season_number") or 0)
            pages_by_number[number] = page
        declared_seasons = season_rows or [
            {
                "compact_id": primary.get("compact_id"),
                "gti": primary.get("gti"),
                "season_number": primary.get("season_number") or 1,
                "title": primary.get("title"),
            }
        ]
        for row in declared_seasons:
            number = int(row.get("season_number") or 0) or 1
            page = pages_by_number.get(number) or {}
            ar_page = page.get("ar") or {}
            en_page = page.get("en") or {}
            episodes = merge_episodes(ar_page.get("episodes") or [], en_page.get("episodes") or [])
            declared = ar_page.get("episode_count") or en_page.get("episode_count") or len(episodes)
            partial = bool(declared and len(episodes) < int(declared))
            episodes_partial = episodes_partial or partial
            season_id = row.get("compact_id") or ar_page.get("compact_id") or en_page.get("compact_id") or f"{compact}-s{number}"
            for episode in episodes:
                episode["show_id"] = str(compact)
                episode["season_id"] = str(season_id)
                episode["season_number"] = str(number)
            seasons.append(
                {
                    "id": season_id,
                    "gti": row.get("gti") or ar_page.get("gti") or en_page.get("gti"),
                    "season_number": str(number),
                    "title_ar": arabic_or_none(ar_page.get("title")),
                    "title_en": en_page.get("title") or (row.get("title") if not has_arabic(row.get("title")) else None) or f"Season {number}",
                    "episode_count": int(declared or len(episodes) or 0),
                    "episodes_partial": partial,
                    "episodes": episodes,
                }
            )
            episode_count += int(declared or len(episodes) or 0)
        seasons.sort(key=lambda item: int(item.get("season_number") or 0))
    else:
        episode_count = 0

    record = {
        "id": str(compact),
        "gti": primary.get("gti") or listing.get("gti"),
        "listing_ids": sorted(
            {
                str(item)
                for item in (
                    [listing.get("listing_id"), detail_ar.get("compact_id"), detail_en.get("compact_id")]
                    + list(detail_ar.get("asins") or [])
                    + list(detail_en.get("asins") or [])
                    + [row.get("compact_id") for row in season_rows]
                )
                if item
            }
        ),
        "type": catalog_type,
        "title_ar": title_ar,
        "title_en": title_en or None,
        "description_ar": arabic_or_none(detail_ar.get("synopsis") or listing.get("synopsis_ar")),
        "description_en": detail_en.get("synopsis") or listing.get("synopsis_en"),
        "arabic_checked_at": _utc_now() if detail_ar else None,
        "year": detail_ar.get("year") or detail_en.get("year") or year_from_date(listing.get("year")),
        "genres": merge_genres(detail_ar.get("genres") or [], detail_en.get("genres") or []),
        "people": merge_people(detail_ar.get("people") or [], detail_en.get("people") or []),
        "studios": detail_ar.get("studios") or detail_en.get("studios") or [],
        "rating": detail_ar.get("rating") or detail_en.get("rating"),
        "imdb_score": detail_ar.get("imdb_score") or detail_en.get("imdb_score"),
        "available": True,
        "duration": detail_ar.get("duration") or detail_en.get("duration"),
        "season_count": len(seasons),
        "episode_count": episode_count,
        "episodes_partial": episodes_partial,
        "seasons": seasons,
        "artwork": artwork,
        "primevideo_url": primevideo_detail_url(str(compact), language="ar"),
        "primevideo_url_en": primevideo_detail_url(str(compact), language="en"),
        "release_date_ar": detail_ar.get("release_date"),
        "release_date_en": detail_en.get("release_date"),
        "is_prime": bool(detail_ar.get("is_prime") or detail_en.get("is_prime")),
    }
    return record
