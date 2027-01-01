from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from primevideo_index.textutil import has_arabic

PAGE_SIZE = 50
ID_SHARD_SIZE = 2000
MAX_SHARD_BYTES = 280_000
WORD_RE = re.compile(r"[0-9A-Za-z\u0600-\u06FF]+")
DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")

SORTS = ("title", "year_desc", "year_asc", "recent", "episodes")


def normalize_search_text(value: Any) -> str:
    text = str(value or "").lower()
    text = DIACRITICS_RE.sub("", text)
    text = text.replace("\u0640", "")
    text = re.sub(r"[أإآٱ]", "ا", text)
    text = text.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    return re.sub(r"\s+", " ", text).strip()


def search_words(value: Any) -> list[str]:
    return WORD_RE.findall(normalize_search_text(value))


def search_prefixes(title_ar: Any, title_en: Any) -> set[str]:
    prefixes: set[str] = set()
    for word in search_words(title_ar) + search_words(title_en):
        prefixes.add(word[:2] if len(word) >= 2 else word)
    return prefixes


def has_arabic_metadata(title: dict[str, Any]) -> bool:
    return has_arabic(title.get("title_ar")) or has_arabic(title.get("description_ar")) or has_arabic(title.get("synopsis_ar"))


def card_entry(entry: dict[str, Any]) -> dict[str, Any]:
    genres = entry.get("genres_ar") or entry.get("genres") or []
    poster = entry.get("poster") or entry.get("poster_fallback")
    logo = entry.get("logo_png") or entry.get("logo") or entry.get("logo_fallback")
    backdrop = entry.get("backdrop") or entry.get("backdrop_fallback")
    return {
        "id": entry.get("id"),
        "title_ar": entry.get("title_ar"),
        "title_en": entry.get("title_en"),
        "year": entry.get("year"),
        "type": entry.get("type"),
        "poster": poster,
        "logo": logo,
        "backdrop": backdrop,
        "has_poster": bool(entry.get("has_poster") or poster),
        "has_logo": bool(entry.get("has_logo") or logo),
        "available": entry.get("available", True),
        "episode_count": entry.get("episode_count") or 0,
        "genres": list(genres),
        "rating": entry.get("rating"),
        "imdb_score": entry.get("imdb_score"),
        "primevideo_url": entry.get("primevideo_url"),
        "first_seen": entry.get("first_seen"),
    }


def _title_key(card: dict[str, Any]) -> str:
    return str(card.get("title_ar") or card.get("title_en") or "")


def sort_cards(cards: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    if sort == "year_desc":
        return sorted(cards, key=lambda item: (-(item.get("year") or 0), _title_key(item), str(item.get("id") or "")))
    if sort == "year_asc":
        return sorted(cards, key=lambda item: (item.get("year") or 9999, _title_key(item), str(item.get("id") or "")))
    if sort == "recent":
        return sorted(cards, key=lambda item: (str(item.get("first_seen") or ""), _title_key(item)), reverse=True)
    if sort == "episodes":
        return sorted(cards, key=lambda item: (-(item.get("episode_count") or 0), _title_key(item), str(item.get("id") or "")))
    return sorted(cards, key=lambda item: (normalize_search_text(_title_key(item)), str(item.get("id") or "")))


def _write_json(path: Path, payload: Any) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path.write_bytes(raw + b"\n")
    return len(raw)


def _write_pages(directory: Path, cards: list[dict[str, Any]], generated_at: str) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    pages = []
    for index in range(0, len(cards), PAGE_SIZE):
        page_no = index // PAGE_SIZE + 1
        chunk = cards[index : index + PAGE_SIZE]
        name = f"{page_no:04d}.json"
        _write_json(
            directory / name,
            {"generated_at": generated_at, "page": page_no, "count": len(chunk), "titles": chunk},
        )
        pages.append(name)
    manifest = {
        "generated_at": generated_at,
        "page_size": PAGE_SIZE,
        "count": len(cards),
        "pages": len(pages),
    }
    _write_json(directory / "index.json", manifest)
    return manifest


def _write_id_pages(directory: Path, cards: list[dict[str, Any]], generated_at: str) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    pages = 0
    for index in range(0, len(cards), PAGE_SIZE):
        pages += 1
        chunk = cards[index : index + PAGE_SIZE]
        _write_json(
            directory / f"{pages:04d}.json",
            {"generated_at": generated_at, "page": pages, "count": len(chunk), "ids": [str(card.get("id") or "") for card in chunk]},
        )
    if not cards:
        pages = 1
        _write_json(directory / "0001.json", {"generated_at": generated_at, "page": 1, "count": 0, "ids": []})
    manifest = {"generated_at": generated_at, "page_size": PAGE_SIZE, "count": len(cards), "pages": pages}
    _write_json(directory / "index.json", manifest)
    return manifest


def _write_id_list(directory: Path, cards: list[dict[str, Any]], generated_at: str) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    shards = []
    total = len(cards)
    for index in range(0, max(total, 1), ID_SHARD_SIZE):
        chunk = cards[index : index + ID_SHARD_SIZE]
        if not cards and index:
            break
        name = f"{index // ID_SHARD_SIZE + 1:04d}.json"
        _write_json(
            directory / name,
            {
                "ids": [str(card.get("id") or "") for card in chunk],
                "year": [card.get("year") or 0 for card in chunk],
                "seen": [card.get("first_seen") or "" for card in chunk],
                "episodes": [card.get("episode_count") or 0 for card in chunk],
                "title": [_title_key(card) for card in chunk],
            },
        )
        shards.append(name)
        if not cards:
            break
    manifest = {"generated_at": generated_at, "count": total, "shards": shards}
    _write_json(directory / "index.json", manifest)
    return manifest


def _card_shard_key(title_id: str) -> str:
    text = "".join(ch for ch in str(title_id).lower() if ch.isalnum())
    return (text[:3] or "xxx")


def write_browse_indexes(
    docs_data_dir: Path,
    catalog_titles: list[dict[str, Any]],
    generated_at: str,
    titles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    browse_dir = docs_data_dir / "browse"
    if browse_dir.exists():
        shutil.rmtree(browse_dir)
    browse_dir.mkdir(parents=True, exist_ok=True)

    titles_by_id = {str(title.get("id")): title for title in titles or [] if title.get("id")}
    cards = []
    for entry in catalog_titles:
        card = card_entry(entry)
        source = titles_by_id.get(str(entry.get("id") or ""), entry)
        if has_arabic_metadata(source) or has_arabic_metadata(entry):
            card["ar"] = 1
        genre_source = source.get("genres") or source.get("genre_rows") or []
        card["genre_ids"] = [
            str(genre.get("id"))
            for genre in genre_source
            if isinstance(genre, dict) and genre.get("id")
        ]
        cards.append(card)

    by_id = {str(card["id"]): card for card in cards if card.get("id")}
    sort_manifests = {
        "title": _write_pages(browse_dir / "pages" / "title", sort_cards(cards, "title"), generated_at)
    }

    filters: dict[str, Any] = {"type": {}, "year": {}, "genre": {}, "art": {}, "recent": {}, "arabic": {}}
    grouped: dict[str, dict[str, list[dict[str, Any]]]] = {
        "type": {},
        "year": {},
        "genre": {},
        "art": {"poster": [], "logo": [], "backdrop": [], "missing": []},
    }
    recent_cards: list[dict[str, Any]] = []
    arabic_cards: list[dict[str, Any]] = []
    genre_labels: dict[str, str] = {}
    for entry, card in zip(catalog_titles, cards, strict=True):
        grouped["type"].setdefault(str(card.get("type") or "MOVIE"), []).append(card)
        year_key = str(card.get("year") or "unknown")
        grouped["year"].setdefault(year_key, []).append(card)
        source = titles_by_id.get(str(card.get("id") or ""), {})
        genre_rows = source.get("genres") or source.get("genre_rows") or []
        if genre_rows:
            for genre in genre_rows:
                if not isinstance(genre, dict) or not genre.get("id"):
                    continue
                genre_id = str(genre["id"])
                grouped["genre"].setdefault(genre_id, []).append(card)
                genre_labels[genre_id] = str(genre.get("title_ar") or genre.get("title_en") or genre_id)
        else:
            for genre_id in card.get("genre_ids") or []:
                grouped["genre"].setdefault(str(genre_id), []).append(card)
        if card.get("has_poster"):
            grouped["art"]["poster"].append(card)
        if card.get("has_logo"):
            grouped["art"]["logo"].append(card)
        if card.get("has_backdrop"):
            grouped["art"]["backdrop"].append(card)
        if not card.get("artwork_complete"):
            grouped["art"]["missing"].append(card)
        if card.get("recent"):
            recent_cards.append(card)
        if card.get("ar"):
            arabic_cards.append(card)

    for kind in ("type", "year", "genre", "art"):
        for key, rows in grouped[kind].items():
            ordered = sort_cards(rows, "title")
            filters[kind][key] = _write_id_pages(browse_dir / "filters" / kind / key, ordered, generated_at)
            _write_id_list(browse_dir / "ids" / kind / key, ordered, generated_at)
    filters["recent"] = _write_id_pages(browse_dir / "filters" / "recent", sort_cards(recent_cards, "title"), generated_at)
    _write_id_list(browse_dir / "ids" / "recent", sort_cards(recent_cards, "title"), generated_at)
    filters["arabic"] = _write_id_pages(browse_dir / "filters" / "arabic", sort_cards(arabic_cards, "title"), generated_at)
    _write_id_list(browse_dir / "ids" / "arabic", sort_cards(arabic_cards, "title"), generated_at)
    _write_id_list(browse_dir / "ids" / "all", sort_cards(cards, "title"), generated_at)

    for card in cards:
        _write_json(browse_dir / "cards" / f"{card['id']}.json", card)

    search_buckets: dict[str, list[dict[str, Any]]] = {}
    for card in cards:
        for prefix in search_prefixes(card.get("title_ar"), card.get("title_en")):
            search_buckets.setdefault(prefix, []).append(
                {
                    "id": card.get("id"),
                    "title_ar": card.get("title_ar"),
                    "title_en": card.get("title_en"),
                    "year": card.get("year"),
                    "type": card.get("type"),
                    "poster": card.get("poster"),
                    **({"ar": 1} if card.get("ar") else {}),
                }
            )
    search_manifest = {"generated_at": generated_at, "prefixes": {}}
    for prefix, rows in sorted(search_buckets.items()):
        rows.sort(key=lambda item: str(item.get("id") or ""))
        safe = prefix.encode("utf-8").hex()
        raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        files = []
        if len(raw) <= MAX_SHARD_BYTES:
            name = f"{safe}.json"
            _write_json(browse_dir / "search" / name, {"prefix": prefix, "count": len(rows), "titles": rows})
            files.append(name)
        else:
            part = 1
            current: list[dict[str, Any]] = []
            current_size = 2
            for row in rows:
                encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if current and current_size + len(encoded) + 1 > MAX_SHARD_BYTES:
                    name = f"{safe}-{part:03d}.json"
                    _write_json(browse_dir / "search" / name, {"prefix": prefix, "count": len(current), "titles": current})
                    files.append(name)
                    part += 1
                    current = []
                    current_size = 2
                current.append(row)
                current_size += len(encoded) + 1
            if current:
                name = f"{safe}-{part:03d}.json"
                _write_json(browse_dir / "search" / name, {"prefix": prefix, "count": len(current), "titles": current})
                files.append(name)
        search_manifest["prefixes"][prefix] = files
    _write_json(browse_dir / "search" / "index.json", search_manifest)

    manifest = {
        "generated_at": generated_at,
        "page_size": PAGE_SIZE,
        "count": len(by_id),
        "default_sort": "title",
        "sorts": sort_manifests,
        "filters": filters,
        "genres": [
            {"id": genre_id, "label": genre_labels.get(genre_id) or genre_id}
            for genre_id in sorted(genre_labels, key=lambda item: genre_labels.get(item) or item)
        ],
        "search": "browse/search/index.json",
    }
    _write_json(browse_dir / "index.json", manifest)
    return manifest
