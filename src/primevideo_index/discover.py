from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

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


ALLOWED_FRONTIER_PREFIXES = (
    "/storefront",
    "/movie",
    "/tv",
    "/kids",
    "/categories",
    "/store",
    "/genre/",
    "/collection/",
    "/browse",
)


def normalize_path(url: str | None) -> str:
    if not url:
        return ""
    path = urlparse(urljoin(BASE_URL, url)).path
    if path.startswith("/-/ar"):
        path = path[5:] or "/"
    return path


def is_allowed_frontier_url(url: str | None) -> bool:
    path = normalize_path(url)
    if not path:
        return False
    lowered = path.lower()
    if "/api" in lowered or "/search" in lowered or "/detail/" in lowered:
        return False
    return any(path == prefix or path.startswith(prefix) for prefix in ALLOWED_FRONTIER_PREFIXES)


def listing_links_from_payload(payload: dict[str, Any], language: str = "ar") -> list[str]:
    """Collect public HTML listing URLs: pagination, see-more browse grids, genres, collections."""
    found: list[str] = []
    seen: set[str] = set()

    def add(url: str | None) -> None:
        absolute = absolute_url(url)
        if not absolute or absolute in seen or not is_allowed_frontier_url(absolute):
            return
        seen.add(absolute)
        found.append(absolute)

    add(next_listing_url(payload))
    body = listing_body(payload)
    for container in body.get("containers") or []:
        if not isinstance(container, dict):
            continue
        see = container.get("seeMore")
        if isinstance(see, dict):
            link = see.get("link") if isinstance(see.get("link"), dict) else {}
            add(link.get("url") or see.get("url"))
        for entity in container.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            link = entity.get("link") if isinstance(entity.get("link"), dict) else {}
            add(link.get("url"))
    return found


def browse_next_url_from_container(container: dict[str, Any], language_hint: str | None) -> str | None:
    token = container.get("paginationServiceToken")
    target = container.get("paginationTargetId")
    start = container.get("paginationStartIndex")
    total = container.get("estimatedTotal")
    entities = container.get("entities") or []
    if not token or not target or start is None or not entities:
        return None
    try:
        start_i = int(start)
        total_i = int(total) if total is not None else None
    except (TypeError, ValueError):
        return None
    if total_i is not None and start_i >= total_i:
        return None
    prefix = "/-/ar" if language_hint == "ar" else ""
    query = urlencode(
        {
            "paginationServiceToken": token,
            "paginationStartIndex": start_i,
            "paginationTargetId": target,
        }
    )
    return f"{prefix}/browse?{query}"


def _query_int(url: str, key: str) -> int | None:
    values = parse_qs(urlparse(url).query).get(key) or []
    if not values:
        return None
    try:
        return int(values[0])
    except (TypeError, ValueError):
        return None


def browse_next_url(payload: dict[str, Any], current_url: str) -> str | None:
    """Return the next HTML browse page.

    Prime Video browse responses often repeat ``paginationStartIndex=20`` even
    after the second page, so the next offset is advanced from the current URL.
    """
    path = normalize_path(current_url)
    if not path.startswith("/browse"):
        return None
    language = "ar" if "/-/ar/" in current_url or current_url.startswith("/-/ar") else "en"
    current_start = _query_int(current_url, "paginationStartIndex") or 0
    body = listing_body(payload)
    for container in body.get("containers") or []:
        if not isinstance(container, dict):
            continue
        entities = container.get("entities") or []
        token = container.get("paginationServiceToken")
        target = container.get("paginationTargetId")
        if not entities or not token or not target:
            continue
        next_start = current_start + len(entities)
        total = container.get("estimatedTotal")
        try:
            total_i = int(total) if total is not None else None
        except (TypeError, ValueError):
            total_i = None
        if total_i is not None and next_start >= total_i:
            return None
        prefix = "/-/ar" if language == "ar" else ""
        query = urlencode(
            {
                "paginationServiceToken": token,
                "paginationStartIndex": next_start,
                "paginationTargetId": target,
            }
        )
        return absolute_url(f"{prefix}/browse?{query}")
    return None


def _public_detail_id(value: str) -> bool:
    text = value.strip()
    if not text or text.startswith("amzn1.") or "/" in text:
        return False
    return text.isalnum() and 10 <= len(text) <= 32


def extract_related_detail_ids(payload: dict[str, Any]) -> list[str]:
    """Collect related detail ids, season selector ids, and customers-also-watched titles."""
    found: list[str] = []
    seen: set[str] = set()

    def add(value: str | None) -> None:
        if not value or value in seen or not _public_detail_id(value):
            return
        seen.add(value)
        found.append(value)

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            entity_type = str(obj.get("entityType") or obj.get("titleType") or "").strip().lower()
            if entity_type in {"episode", "trailer", "bonus content"}:
                return
            for key, value in obj.items():
                if key in {"url", "seasonLink", "link"} and isinstance(value, str):
                    add(extract_detail_id(value))
                elif key == "titleID" and isinstance(value, str) and _public_detail_id(value):
                    add(value)
                else:
                    walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(payload)
    return found
