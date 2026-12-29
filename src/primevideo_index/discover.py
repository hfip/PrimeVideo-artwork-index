from __future__ import annotations

from typing import Any
from urllib.parse import urljoin, urlparse

from primevideo_index.artwork import extract_listing_images
from primevideo_index.config import BASE_URL, GENRE_SLUGS, LISTING_PATHS
from primevideo_index.hydration import listing_body
from primevideo_index.textutil import clean_text, extract_detail_id


SKIP_ENTITY_TYPES = {
    "promotion",
    "channel",
    "live",
    "station",
}


def absolute_url(url: str | None) -> str | None:
    if not url:
        return None
    return urljoin(BASE_URL + "/", url)


def listing_seed_paths() -> list[str]:
    paths = list(LISTING_PATHS)
    for slug in GENRE_SLUGS:
        paths.append(f"/genre/{slug}")
    return paths


def _entity_type(entity: dict[str, Any]) -> str | None:
    raw = clean_text(entity.get("entityType") or entity.get("titleType") or "")
    return raw or None


def catalog_type_for_entity(entity_type: str | None) -> str | None:
    text = (entity_type or "").strip().lower()
    if text in {"movie", "movies"}:
        return "MOVIE"
    if text in {"tv show", "tvshow", "season", "series", "show"}:
        return "SERIES"
    if text in {"event", "sport", "sports"}:
        return "PROGRAM"
    return None


def parse_listing_entities(payload: dict[str, Any]) -> list[dict[str, Any]]:
    body = listing_body(payload)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for container in body.get("containers") or []:
        if not isinstance(container, dict):
            continue
        container_title = clean_text(container.get("title") or container.get("text") or "")
        for entity in container.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            link = entity.get("link") if isinstance(entity.get("link"), dict) else {}
            listing_id = clean_text(entity.get("titleID") or entity.get("impressionId") or "")
            if not listing_id:
                listing_id = extract_detail_id(link.get("url")) or ""
            if not listing_id or listing_id in seen:
                continue
            entity_type = _entity_type(entity)
            catalog_type = catalog_type_for_entity(entity_type)
            if entity_type and entity_type.lower() in SKIP_ENTITY_TYPES:
                continue
            if not catalog_type and not extract_detail_id(link.get("url")):
                continue
            seen.add(listing_id)
            images = extract_listing_images(entity.get("images") if isinstance(entity.get("images"), dict) else {})
            found.append(
                {
                    "listing_id": listing_id,
                    "gti": clean_text(entity.get("gti") or "") or None,
                    "title": clean_text(entity.get("displayTitle") or entity.get("title") or ""),
                    "synopsis": clean_text(entity.get("synopsis") or "") or None,
                    "year": entity.get("releaseYear"),
                    "entity_type": entity_type,
                    "type": catalog_type,
                    "url": absolute_url(link.get("url")),
                    "container": container_title or None,
                    "artwork": images,
                }
            )
    return found


def genre_paths_from_categories(payload: dict[str, Any]) -> list[str]:
    body = listing_body(payload)
    paths: list[str] = []
    seen: set[str] = set()
    for container in body.get("containers") or []:
        if not isinstance(container, dict):
            continue
        for entity in container.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            link = entity.get("link") if isinstance(entity.get("link"), dict) else {}
            url = link.get("url") or ""
            path = urlparse(urljoin(BASE_URL, url)).path
            if "/genre/" not in path:
                continue
            slug = path.rstrip("/").split("/genre/", 1)[-1]
            if slug and slug not in seen:
                seen.add(slug)
                paths.append(f"/genre/{slug}")
    return paths


def next_listing_url(payload: dict[str, Any]) -> str | None:
    body = listing_body(payload)
    pagination = body.get("pagination") if isinstance(body.get("pagination"), dict) else {}
    url = pagination.get("url")
    return absolute_url(url) if url else None


def listing_region(payload: dict[str, Any]) -> str | None:
    body = listing_body(payload)
    region = body.get("homeRegion")
    return str(region) if region else None
