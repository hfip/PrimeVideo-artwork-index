from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from primevideo_index.artwork import artwork_complete
from primevideo_index.config import SQLITE_RELEASE_URL
from primevideo_index.feed import write_feed
from primevideo_index.state import compact_state, content_fingerprint, rebuild_first_seen, utc_now
from primevideo_index.textutil import strip_wrapping_quotes

SCHEMA = """
CREATE TABLE IF NOT EXISTS titles (
  id TEXT PRIMARY KEY,
  gti TEXT,
  type TEXT NOT NULL,
  title_ar TEXT,
  title_en TEXT,
  description_ar TEXT,
  description_en TEXT,
  year INTEGER,
  rating TEXT,
  imdb_score REAL,
  available INTEGER,
  duration INTEGER,
  season_count INTEGER,
  episode_count INTEGER,
  episodes_partial INTEGER,
  primevideo_url TEXT,
  first_seen TEXT,
  last_seen TEXT,
  removed_at TEXT
);
CREATE TABLE IF NOT EXISTS seasons (
  id TEXT PRIMARY KEY,
  title_id TEXT NOT NULL,
  gti TEXT,
  season_number TEXT,
  title_ar TEXT,
  title_en TEXT,
  episode_count INTEGER,
  episodes_partial INTEGER,
  FOREIGN KEY(title_id) REFERENCES titles(id)
);
CREATE TABLE IF NOT EXISTS episodes (
  id TEXT PRIMARY KEY,
  title_id TEXT NOT NULL,
  season_id TEXT,
  season_number TEXT,
  episode_number INTEGER,
  title_ar TEXT,
  title_en TEXT,
  description_ar TEXT,
  description_en TEXT,
  duration INTEGER,
  thumbnail TEXT,
  available INTEGER,
  url TEXT,
  release_date TEXT,
  first_seen TEXT,
  FOREIGN KEY(title_id) REFERENCES titles(id)
);
CREATE TABLE IF NOT EXISTS artwork (
  title_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  url TEXT,
  PRIMARY KEY (title_id, kind)
);
CREATE TABLE IF NOT EXISTS genres (
  title_id TEXT NOT NULL,
  genre_id TEXT,
  title_ar TEXT,
  title_en TEXT
);
CREATE TABLE IF NOT EXISTS people (
  title_id TEXT NOT NULL,
  person_id TEXT,
  name_ar TEXT,
  name_en TEXT,
  role TEXT
);
CREATE INDEX IF NOT EXISTS idx_titles_type ON titles(type);
CREATE INDEX IF NOT EXISTS idx_episodes_title ON episodes(title_id);
CREATE INDEX IF NOT EXISTS idx_seasons_title ON seasons(title_id);
CREATE INDEX IF NOT EXISTS idx_genres_title ON genres(title_id);
CREATE INDEX IF NOT EXISTS idx_people_title ON people(title_id);
"""

ARTWORK_KINDS = (
    "poster",
    "poster_ar",
    "poster_en",
    "logo",
    "logo_ar",
    "logo_en",
    "logo_png",
    "backdrop",
    "backdrop_ar",
    "backdrop_en",
    "packshot",
    "titleshot",
    "covershot",
    "heroshot",
    "thumbnail",
)


def write_json(path: Path, payload: Any, *, compact: bool = False) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False
        except OSError:
            pass
    path.write_text(text, encoding="utf-8")
    return True


def catalog_entry(title: dict[str, Any], recent_ids: set[str] | None = None) -> dict[str, Any]:
    art = title.get("artwork") or {}
    recent_ids = recent_ids or set()
    genres_ar = [g.get("title_ar") for g in title.get("genres") or [] if g and g.get("title_ar")]
    genres = [g.get("title_ar") or g.get("title_en") for g in title.get("genres") or [] if g]
    return {
        "id": title.get("id"),
        "gti": title.get("gti"),
        "type": title.get("type"),
        "type_ar": {"MOVIE": "فيلم", "SERIES": "مسلسل", "PROGRAM": "برنامج"}.get(
            title.get("type"), title.get("type")
        ),
        "title_ar": title.get("title_ar"),
        "title_en": title.get("title_en"),
        "year": title.get("year"),
        "genres": genres,
        "genres_ar": genres_ar,
        "rating": title.get("rating"),
        "imdb_score": title.get("imdb_score"),
        "available": bool(title.get("available", True)),
        "poster": art.get("poster"),
        "poster_fallback": next(
            (
                url
                for url in (
                    art.get("packshot"),
                    art.get("poster_en"),
                    art.get("titleshot"),
                    art.get("heroshot"),
                    art.get("backdrop"),
                )
                if url and url != art.get("poster")
            ),
            art.get("poster"),
        ),
        "logo": art.get("logo"),
        "logo_png": art.get("logo_png") or art.get("logo"),
        "logo_fallback": art.get("logo_en") or art.get("logo_ar"),
        "backdrop": art.get("backdrop"),
        "backdrop_fallback": art.get("heroshot") or art.get("backdrop_en") or art.get("covershot"),
        "has_poster": bool(art.get("poster")),
        "has_logo": bool(art.get("logo")),
        "has_backdrop": bool(art.get("backdrop")),
        "artwork_complete": artwork_complete(art),
        "season_count": title.get("season_count") or 0,
        "episode_count": title.get("episode_count") or 0,
        "episodes_partial": bool(title.get("episodes_partial")),
        "duration": title.get("duration"),
        "primevideo_url": title.get("primevideo_url"),
        "first_seen": title.get("first_seen"),
        "recent": str(title.get("id") or "") in recent_ids,
    }


def build_stats(titles: list[dict[str, Any]], *, generated_at: str, region: str | None = None) -> dict[str, Any]:
    available = [t for t in titles if t.get("available", True)]
    posters = sum(1 for t in titles if (t.get("artwork") or {}).get("poster") or t.get("poster"))
    logos = sum(1 for t in titles if (t.get("artwork") or {}).get("logo") or t.get("logo"))
    backdrops = sum(1 for t in titles if (t.get("artwork") or {}).get("backdrop") or t.get("backdrop"))
    total = len(titles)
    episodes = sum(int(t.get("episode_count") or 0) for t in titles)
    from primevideo_index.textutil import has_arabic

    arabic_titles = sum(1 for t in titles if has_arabic(t.get("title_ar")))
    arabic_synopses = sum(1 for t in titles if has_arabic(t.get("description_ar")))
    arabic_genres = sum(
        1
        for t in titles
        if any(has_arabic((genre or {}).get("title_ar")) for genre in (t.get("genres") or []) if isinstance(genre, dict))
    )

    def pct(part: int) -> float:
        return round((part / total) * 100, 1) if total else 0.0

    return {
        "generated_at": generated_at,
        "last_updated": generated_at,
        "total_titles": total,
        "available_titles": len(available),
        "unavailable_titles": total - len(available),
        "movies": sum(1 for t in titles if t.get("type") == "MOVIE"),
        "series": sum(1 for t in titles if t.get("type") == "SERIES"),
        "programs": sum(1 for t in titles if t.get("type") == "PROGRAM"),
        "episodes": episodes,
        "poster_coverage": posters,
        "logo_coverage": logos,
        "backdrop_coverage": backdrops,
        "poster_coverage_pct": pct(posters),
        "logo_coverage_pct": pct(logos),
        "backdrop_coverage_pct": pct(backdrops),
        "arabic_title_coverage": arabic_titles,
        "arabic_title_coverage_pct": pct(arabic_titles),
        "arabic_synopsis_coverage": arabic_synopses,
        "arabic_synopsis_coverage_pct": pct(arabic_synopses),
        "arabic_genre_coverage": arabic_genres,
        "arabic_genre_coverage_pct": pct(arabic_genres),
        "observed_region": region,
    }


def _series_rank(title: dict[str, Any]) -> int:
    return 1 if str(title.get("type") or "").upper() in {"SERIES", "SHOW"} else 0


def _title_rank(title: dict[str, Any]) -> tuple[Any, ...]:
    return (
        _series_rank(title),
        str(title.get("last_seen") or ""),
        str(title.get("id") or ""),
    )


def _season_rank(title: dict[str, Any], season: dict[str, Any]) -> tuple[Any, ...]:
    episodes = [episode for episode in (season.get("episodes") or []) if isinstance(episode, dict)]
    return (
        0 if season.get("episodes_partial") else 1,
        len(episodes),
        int(season.get("episode_count") or 0),
        _series_rank(title),
        str(title.get("last_seen") or ""),
        str(title.get("id") or ""),
    )


def _episode_rank(
    title: dict[str, Any],
    season: dict[str, Any],
    episode: dict[str, Any],
    season_owner: str | None,
) -> tuple[Any, ...]:
    filled = sum(
        1
        for key in ("title_ar", "title_en", "description_ar", "description_en", "thumbnail", "url")
        if episode.get(key)
    )
    title_id = str(title.get("id") or "")
    return (
        1 if season_owner and title_id == season_owner else 0,
        filled,
        1 if episode.get("available", True) else 0,
        str(title.get("last_seen") or ""),
        title_id,
        str(season.get("id") or ""),
    )


def unique_titles_for_sqlite(titles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chosen: dict[str, dict[str, Any]] = {}
    for title in titles:
        title_id = str(title.get("id") or "")
        if not title_id:
            continue
        current = chosen.get(title_id)
        if current is None or _title_rank(title) >= _title_rank(current):
            chosen[title_id] = title
    return [chosen[key] for key in sorted(chosen)]


def sqlite_season_and_episode_winners(
    titles: list[dict[str, Any]],
) -> tuple[dict[str, tuple[str, dict[str, Any]]], dict[str, tuple[str, str, dict[str, Any]]]]:
    """Pick one SQLite row per season id and episode id.

    Season and episode compact ids are globally unique on Prime Video, but the
    same id can appear on more than one title record after shard merge or alias
    collapse. SQLite stores those ids as primary keys, so export must keep a
    single deterministic winner.
    """
    season_winners: dict[str, tuple[tuple[Any, ...], str, dict[str, Any]]] = {}
    for title in titles:
        title_id = str(title.get("id") or "")
        if not title_id:
            continue
        for season in title.get("seasons") or []:
            if not isinstance(season, dict):
                continue
            season_id = str(season.get("id") or "")
            if not season_id:
                continue
            rank = _season_rank(title, season)
            current = season_winners.get(season_id)
            if current is None or rank > current[0]:
                season_winners[season_id] = (rank, title_id, season)

    owners = {season_id: title_id for season_id, (_rank, title_id, _season) in season_winners.items()}
    episode_winners: dict[str, tuple[tuple[Any, ...], str, str, dict[str, Any]]] = {}
    for title in titles:
        title_id = str(title.get("id") or "")
        if not title_id:
            continue
        for season in title.get("seasons") or []:
            if not isinstance(season, dict):
                continue
            season_id = str(season.get("id") or "")
            if not season_id:
                continue
            for episode in season.get("episodes") or []:
                if not isinstance(episode, dict):
                    continue
                episode_id = str(episode.get("id") or "")
                if not episode_id:
                    continue
                rank = _episode_rank(title, season, episode, owners.get(season_id))
                current = episode_winners.get(episode_id)
                if current is None or rank > current[0]:
                    episode_winners[episode_id] = (rank, title_id, season_id, episode)
    return (
        {season_id: (title_id, season) for season_id, (_rank, title_id, season) in season_winners.items()},
        {
            episode_id: (title_id, season_id, episode)
            for episode_id, (_rank, title_id, season_id, episode) in episode_winners.items()
        },
    )


def write_sqlite(path: Path, titles: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    unique_titles = unique_titles_for_sqlite(titles)
    season_winners, episode_winners = sqlite_season_and_episode_winners(unique_titles)
    episodes_by_season: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for episode_id, (episode_title_id, episode_season_id, episode) in episode_winners.items():
        episodes_by_season.setdefault(episode_season_id, []).append((episode_id, episode_title_id, episode))
    conn = sqlite3.connect(path)
    try:
        conn.executescript(SCHEMA)
        inserted_seasons: set[str] = set()
        for title in unique_titles:
            title_id = str(title.get("id") or "")
            art = title.get("artwork") or {}
            conn.execute(
                """
                INSERT OR REPLACE INTO titles (
                  id, gti, type, title_ar, title_en, description_ar, description_en, year,
                  rating, imdb_score, available, duration, season_count, episode_count,
                  episodes_partial, primevideo_url, first_seen, last_seen, removed_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    title_id,
                    title.get("gti"),
                    title.get("type"),
                    title.get("title_ar"),
                    title.get("title_en"),
                    title.get("description_ar"),
                    title.get("description_en"),
                    title.get("year"),
                    title.get("rating"),
                    title.get("imdb_score"),
                    int(bool(title.get("available", True))),
                    title.get("duration"),
                    title.get("season_count") or 0,
                    title.get("episode_count") or 0,
                    int(bool(title.get("episodes_partial"))),
                    title.get("primevideo_url"),
                    title.get("first_seen"),
                    title.get("last_seen"),
                    title.get("removed_at"),
                ),
            )
            seen_artwork: set[str] = set()
            for kind in ARTWORK_KINDS:
                url = art.get(kind)
                if url and kind not in seen_artwork:
                    seen_artwork.add(kind)
                    conn.execute(
                        "INSERT OR REPLACE INTO artwork(title_id, kind, url) VALUES (?,?,?)",
                        (title_id, kind, url),
                    )
            for genre in title.get("genres") or []:
                conn.execute(
                    "INSERT INTO genres(title_id, genre_id, title_ar, title_en) VALUES (?,?,?,?)",
                    (title_id, genre.get("id"), genre.get("title_ar"), genre.get("title_en")),
                )
            for person in title.get("people") or []:
                conn.execute(
                    "INSERT INTO people(title_id, person_id, name_ar, name_en, role) VALUES (?,?,?,?,?)",
                    (
                        title_id,
                        person.get("id"),
                        person.get("name_ar"),
                        person.get("name_en"),
                        person.get("role"),
                    ),
                )
            for season in title.get("seasons") or []:
                if not isinstance(season, dict):
                    continue
                season_id = str(season.get("id") or "")
                winner = season_winners.get(season_id)
                if not season_id or winner is None or winner[0] != title_id or season_id in inserted_seasons:
                    continue
                winning_season = winner[1]
                inserted_seasons.add(season_id)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO seasons(
                      id, title_id, gti, season_number, title_ar, title_en, episode_count, episodes_partial
                    ) VALUES (?,?,?,?,?,?,?,?)
                    """,
                    (
                        season_id,
                        title_id,
                        winning_season.get("gti"),
                        winning_season.get("season_number"),
                        winning_season.get("title_ar"),
                        winning_season.get("title_en"),
                        winning_season.get("episode_count") or len(winning_season.get("episodes") or []),
                        int(bool(winning_season.get("episodes_partial"))),
                    ),
                )
                for episode_id, _episode_title_id, episode in episodes_by_season.get(season_id, []):
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO episodes(
                          id, title_id, season_id, season_number, episode_number, title_ar, title_en,
                          description_ar, description_en, duration, thumbnail, available, url,
                          release_date, first_seen
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        (
                            episode_id,
                            title_id,
                            season_id,
                            episode.get("season_number") or winning_season.get("season_number"),
                            episode.get("number"),
                            episode.get("title_ar"),
                            episode.get("title_en"),
                            episode.get("description_ar"),
                            episode.get("description_en"),
                            episode.get("duration"),
                            episode.get("thumbnail"),
                            int(bool(episode.get("available", True))),
                            episode.get("url"),
                            episode.get("release_date"),
                            episode.get("first_seen"),
                        ),
                    )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    vacuum = sqlite3.connect(path)
    try:
        vacuum.execute("VACUUM")
        vacuum.commit()
    finally:
        vacuum.close()


def gzip_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=9, mtime=0) as dst:
            shutil.copyfileobj(src, dst)


def render_llms_txt(stats: dict[str, Any] | None = None) -> str:
    stats = stats or {}
    return f"""# Prime Video Arabic & English Metadata Index

> Open dataset of Prime Video movies, series, and programs: bilingual metadata, official artwork reference URLs, seasons, and episodes.
> Sources: public Prime Video HTML pages and embedded hydration JSON. robots.txt is honored. `/api` and `/search` are not requested.

Project: https://github.com/hfip/PrimeVideo-artwork-index
Dashboard: https://hfip.github.io/PrimeVideo-artwork-index/
Agent guide: AGENTS.md
License: MIT for code. Metadata and artwork remain with their owners.

## What this dataset is for

Use it to:
- Look up poster, logo, and backdrop reference URLs
- Search Arabic and English titles and genres
- Match a local library by Prime Video compact id or GTI
- Track newly added titles, seasons, episodes, and removals

This project stores publicly accessible metadata and reference URLs only. It does not host, mirror, distribute, or provide access to video streams, audio files, DRM content, or image binaries.

## Files

Canonical search JSON lives in `data/`. GitHub Pages reads a mirror from `docs/data/`: paged browse files, stats, recent updates, and slim per-title details. Full title records, checksummed shards, and the gzipped SQLite database are published on the rolling `data-latest` release and are not committed.

| File | Purpose |
| --- | --- |
| `data/catalog.json` | Full compact title index, published as `data-latest` asset `catalog.json.gz` and rebuilt locally from title records or `data/catalog/` shards |
| `data/catalog/index.json` and `data/catalog/<shard>.json` | Sharded catalog index rebuilt locally. The dashboard uses generated `docs/data/browse/` pages instead |
| `data/recent.json` | Newly added titles, seasons, episodes, and removals |
| `data/stats.json` | Counts by type, artwork coverage, last updated |
| `data/state.json` | Compact crawl queue, first-seen dates, and content fingerprint. Bulky `resolved_ids`, `titles`, and `listing_artwork` maps are published as `data-latest` asset `state-bulk.json.gz` |
| `{SQLITE_RELEASE_URL}` | Gzipped normalized SQLite database |
| `https://github.com/hfip/PrimeVideo-artwork-index/releases/download/data-latest/manifest.json` | Release shard list with SHA-256 checksums |
| `https://github.com/hfip/PrimeVideo-artwork-index/releases/download/data-latest/titles-<prefix>.json.gz` | Full title records sharded by the first two id characters |
| `docs/data/titles/<id>.json` | Slim dashboard details: descriptions, people, and episode summaries |
| `docs/feed.xml` | Atom feed of new titles and episodes |
| `schema/*.schema.json` | JSON Schema (draft 2020-12) for catalog, stats, recent, title records, and the release manifest |

Current snapshot: {stats.get("total_titles", 0)} titles, {stats.get("episodes", 0)} episodes, last updated {stats.get("last_updated") or "n/a"}. Observed storefront region: {stats.get("observed_region") or "n/a"}.

## JSON Schema

Consumers can validate downloaded files against the published schemas:

- Catalog: https://hfip.github.io/PrimeVideo-artwork-index/schema/catalog.schema.json
- Stats: https://hfip.github.io/PrimeVideo-artwork-index/schema/stats.schema.json
- Recent updates: https://hfip.github.io/PrimeVideo-artwork-index/schema/recent.schema.json
- Title records: https://hfip.github.io/PrimeVideo-artwork-index/schema/title.schema.json

The indexer validates exported JSON with `python -m primevideo_index --mode validate` before a daily run commits data.

## catalog.json schema

```json
{{
  "generated_at": "ISO-8601",
  "count": 0,
  "titles": [
    {{
      "id": "0M1QP2ZSCW1HZOHASFENK2P9ZM",
      "type": "MOVIE",
      "title_ar": "<Arabic title>",
      "title_en": "Example Movie Title",
      "year": 2026,
      "poster": "https://m.media-amazon.com/images/S/pv-target-images/...",
      "logo_png": "https://m.media-amazon.com/images/S/pv-target-images/....png",
      "backdrop": "https://m.media-amazon.com/images/S/pv-target-images/..."
    }}
  ]
}}
```

Artwork URLs are official Amazon CDN references as published on public Prime Video pages. Image binaries are not stored.

## SQLite

Download the gzipped database from the rolling release, then decompress it:

```bash
curl -L -o primevideo.sqlite.gz {SQLITE_RELEASE_URL}
gunzip -k primevideo.sqlite.gz
```

Local indexer runs still write `data/primevideo.sqlite.gz`. That file is gitignored.

```sql
SELECT title_ar, title_en, year, type, primevideo_url
FROM titles
WHERE type = 'SERIES' AND available = 1
ORDER BY year DESC;
```

```sql
SELECT t.title_ar, a.kind, a.url
FROM titles t
JOIN artwork a ON a.title_id = t.id
WHERE t.id = '0M1QP2ZSCW1HZOHASFENK2P9ZM';
```

```sql
SELECT season_number, episode_number, title_ar, url
FROM episodes
WHERE title_id = '0M1QP2ZSCW1HZOHASFENK2P9ZM' AND available = 1
ORDER BY season_number, episode_number;
```

Tables: `titles`, `seasons`, `episodes`, `artwork`, `genres`, `people`.

## Usage notes for media apps

- Prefer `poster`, `logo_png`, and `backdrop` from `catalog.json`; they are already direct high-res URLs.
- Match libraries by compact `id` first, then by `gti`, then by normalized title + year.
- Re-fetch `stats.json` or `recent.json` to detect catalog changes.
- Subscribe to `docs/feed.xml` for new titles and episodes.
- Episode rows come from public detail HTML. When a season declares more episodes than the page includes, `episodes_partial` is true.
- AI coding agents should read `AGENTS.md` for exact schemas, matching rules, and edit guardrails.

## Scanner

```bash
python -m primevideo_index --mode smoke
python -m primevideo_index --mode backfill --max-titles 40 --with-episodes
python -m primevideo_index --mode daily
python -m primevideo_index --mode validate
```

## Disclaimer

This project is an independent, unofficial open-source metadata indexing tool and is not affiliated with, endorsed by, or sponsored by any streaming platform or media network.

It stores publicly accessible metadata and reference URLs only. It does not host, mirror, distribute, or provide access to any video streams, audio files, DRM content, or image binaries.

All titles, descriptions, trademarks, and artwork remain the exclusive property of their respective copyright and trademark owners.

Code is released under the MIT license. Any takedown or removal requests will be honored promptly.
"""


def catalog_shard_key(title_id: str) -> str:
    text = "".join(ch for ch in str(title_id).lower() if ch.isalnum())
    return (text[:2] or "xx")


def compact_catalog_entry(entry: dict[str, Any]) -> dict[str, Any]:
    keep = (
        "id",
        "type",
        "type_ar",
        "title_ar",
        "title_en",
        "year",
        "genres",
        "genres_ar",
        "rating",
        "imdb_score",
        "available",
        "poster",
        "poster_fallback",
        "logo",
        "logo_png",
        "logo_fallback",
        "backdrop",
        "backdrop_fallback",
        "has_poster",
        "has_logo",
        "has_backdrop",
        "episode_count",
        "primevideo_url",
        "recent",
        "artwork_complete",
        "first_seen",
        "gti",
    )
    return {key: entry.get(key) for key in keep}


def slim_title_detail(title: dict[str, Any]) -> dict[str, Any]:
    seasons = []
    for season in title.get("seasons") or []:
        episodes = []
        for episode in season.get("episodes") or []:
            episodes.append(
                {
                    "id": episode.get("id"),
                    "number": episode.get("number"),
                    "title_ar": episode.get("title_ar"),
                    "title_en": episode.get("title_en"),
                    "duration": episode.get("duration"),
                    "url": episode.get("url"),
                }
            )
        seasons.append(
            {
                "season_number": season.get("season_number"),
                "title_ar": season.get("title_ar"),
                "episode_count": season.get("episode_count") or len(episodes),
                "episodes_partial": season.get("episodes_partial"),
                "episodes": episodes,
            }
        )
    return {
        "id": title.get("id"),
        "description_ar": title.get("description_ar"),
        "description_en": title.get("description_en"),
        "people": title.get("people") or [],
        "seasons": seasons,
    }


def write_catalog_shards(directory: Path, entries: list[dict[str, Any]], generated_at: str) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        grouped.setdefault(catalog_shard_key(str(entry.get("id") or "")), []).append(compact_catalog_entry(entry))
    shards = []
    for key in sorted(grouped):
        filename = f"{key}.json"
        payload = {"generated_at": generated_at, "shard": key, "count": len(grouped[key]), "titles": grouped[key]}
        write_json(directory / filename, payload, compact=True)
        shards.append({"id": key, "file": filename, "count": len(grouped[key])})
    manifest = {"generated_at": generated_at, "count": len(entries), "shards": shards}
    write_json(directory / "index.json", manifest, compact=True)
    for stale in directory.glob("*.json"):
        if stale.name != "index.json" and stale.stem not in grouped:
            stale.unlink()
    return manifest


def write_release_shards(release_dir: Path, titles: list[dict[str, Any]], generated_at: str) -> dict[str, Any]:
    if release_dir.exists():
        shutil.rmtree(release_dir)
    release_dir.mkdir(parents=True, exist_ok=True)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for title in titles:
        grouped.setdefault(catalog_shard_key(str(title.get("id") or "")), []).append(title)
    shards = []
    for key in sorted(grouped):
        name = f"titles-{key}.json.gz"
        raw = json.dumps(grouped[key], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        path = release_dir / name
        with gzip.open(path, "wb", compresslevel=9) as handle:
            handle.write(raw)
        shards.append(
            {
                "prefix": key,
                "name": name,
                "count": len(grouped[key]),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "bytes": path.stat().st_size,
            }
        )
    manifest = {"generated_at": generated_at, "shards": shards}
    write_json(release_dir / "manifest.json", manifest, compact=True)
    return manifest


def build_dashboard_data(
    *,
    data_dir: Path,
    docs_data_dir: Path,
    titles: list[dict[str, Any]],
) -> dict[str, Any]:
    """Regenerate dashboard catalog shards and slim title details from full records."""
    from primevideo_index.arabic import sanitize_arabic_fields

    titles = [sanitize_arabic_fields(title) for title in titles]
    stats_path = data_dir / "stats.json"
    recent_path = data_dir / "recent.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.exists() else {}
    recent = json.loads(recent_path.read_text(encoding="utf-8")) if recent_path.exists() else {"items": []}
    recent_ids = {
        str(item["id"])
        for item in recent.get("items") or []
        if isinstance(item, dict) and item.get("kind") == "title" and item.get("id")
    }
    generated_at = str(stats.get("generated_at") or utc_now())
    catalog_titles = [catalog_entry(title, recent_ids) for title in titles]
    catalog_titles.sort(key=lambda item: ((item.get("title_ar") or ""), str(item.get("id") or "")))
    docs_data_dir.mkdir(parents=True, exist_ok=True)
    docs_titles_dir = docs_data_dir / "titles"
    docs_titles_dir.mkdir(parents=True, exist_ok=True)
    from primevideo_index.browse import write_browse_indexes

    manifest = write_browse_indexes(docs_data_dir, catalog_titles, generated_at, titles)
    stale_catalog = docs_data_dir / "catalog"
    if stale_catalog.exists():
        shutil.rmtree(stale_catalog)
    titles_by_id = {str(title.get("id")): title for title in titles if title.get("id")}
    for title_id, title in titles_by_id.items():
        write_json(docs_titles_dir / f"{title_id}.json", slim_title_detail(title), compact=True)
    for stale in docs_titles_dir.glob("*.json"):
        if stale.stem not in titles_by_id:
            stale.unlink()
    for name in ("recent.json", "stats.json"):
        source = data_dir / name
        if source.exists():
            shutil.copy2(source, docs_data_dir / name)
    expected = int(stats.get("total_titles") or 0)
    if expected and int(manifest.get("count") or 0) != expected:
        raise RuntimeError(
            f"Dashboard catalog has {manifest.get('count')} titles but stats.json lists {expected}"
        )
    return {"titles": len(titles_by_id), "catalog": int(manifest.get("count") or 0), "generated_at": generated_at}


def export_outputs(
    *,
    data_dir: Path,
    docs_data_dir: Path,
    root: Path,
    titles: list[dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any]:
    generated_at = utc_now()
    from primevideo_index.arabic import sanitize_arabic_fields

    titles = [sanitize_arabic_fields(title) for title in titles]
    for title in titles:
        if title.get("title_ar"):
            title["title_ar"] = strip_wrapping_quotes(title.get("title_ar"))
        if title.get("title_en"):
            title["title_en"] = strip_wrapping_quotes(title.get("title_en"))
    rebuild_first_seen(state, titles)
    recent_items = list(state.get("recent") or [])
    recent_ids = {str(item["id"]) for item in recent_items if item.get("kind") == "title" and item.get("id")}
    catalog_titles = [catalog_entry(title, recent_ids) for title in titles]
    catalog_titles.sort(key=lambda item: ((item.get("title_ar") or ""), str(item.get("id") or "")))
    stats = build_stats(
        titles,
        generated_at=generated_at,
        region=state.get("observed_region"),
    )
    fingerprint = content_fingerprint(titles)
    state["fingerprint"] = fingerprint
    state["updated_at"] = generated_at

    catalog = {"generated_at": generated_at, "count": len(catalog_titles), "titles": catalog_titles}
    recent = {"generated_at": generated_at, "count": len(recent_items), "items": recent_items}

    data_dir.mkdir(parents=True, exist_ok=True)
    docs_data_dir.mkdir(parents=True, exist_ok=True)
    titles_dir = data_dir / "titles"
    docs_titles_dir = docs_data_dir / "titles"
    titles_dir.mkdir(parents=True, exist_ok=True)
    docs_titles_dir.mkdir(parents=True, exist_ok=True)

    write_json(data_dir / "catalog.json", catalog, compact=True)
    catalog_manifest = write_catalog_shards(data_dir / "catalog", catalog_titles, generated_at)
    from primevideo_index.browse import write_browse_indexes

    write_browse_indexes(docs_data_dir, catalog_titles, generated_at, titles)
    stale_docs_catalog = docs_data_dir / "catalog"
    if stale_docs_catalog.exists():
        shutil.rmtree(stale_docs_catalog)
    write_release_shards(data_dir / "release", titles, generated_at)
    write_json(data_dir / "recent.json", recent)
    write_json(data_dir / "stats.json", stats)
    episode_ids = []
    for title in titles:
        for season in title.get("seasons") or []:
            for episode in season.get("episodes") or []:
                if episode.get("id"):
                    episode_ids.append(str(episode["id"]))
    state["_episode_ids"] = episode_ids
    compacted = compact_state(state)
    state.clear()
    state.update(compacted)
    if titles and not (state.get("resolved_ids") or state.get("titles")):
        from primevideo_index.bulk_store import rebuild_bulk_from_records

        rebuilt = rebuild_bulk_from_records(titles)
        state["resolved_ids"] = rebuilt["resolved_ids"]
        state["titles"] = rebuilt["titles"]
        if not state.get("listing_artwork"):
            state["listing_artwork"] = rebuilt["listing_artwork"]
    (data_dir / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    from primevideo_index.bulk_store import write_bulk_release_assets

    write_bulk_release_assets(data_dir)
    write_sqlite(data_dir / "primevideo.sqlite", titles)

    for title in titles:
        write_json(titles_dir / f"{title['id']}.json", title, compact=True)

    llms = render_llms_txt(stats)
    llms_path = root / "llms.txt"
    docs_llms_path = root / "docs" / "llms.txt"
    if not llms_path.exists() or llms_path.read_text(encoding="utf-8") != llms:
        llms_path.write_text(llms, encoding="utf-8")
    docs_llms_path.parent.mkdir(parents=True, exist_ok=True)
    if not docs_llms_path.exists() or docs_llms_path.read_text(encoding="utf-8") != llms:
        docs_llms_path.write_text(llms, encoding="utf-8")

    for name in ("recent.json", "stats.json"):
        shutil.copy2(data_dir / name, docs_data_dir / name)
    stale_catalog = docs_data_dir / "catalog.json"
    if stale_catalog.exists():
        stale_catalog.unlink()
    gzip_file(data_dir / "primevideo.sqlite", data_dir / "primevideo.sqlite.gz")
    write_feed(
        root / "docs" / "feed.xml",
        titles=titles,
        recent_items=recent_items,
        generated_at=generated_at,
    )
    for stale in ("state.json", "primevideo.sqlite", "primevideo.sqlite.gz"):
        stale_path = docs_data_dir / stale
        if stale_path.exists():
            stale_path.unlink()
    titles_by_id = {str(title.get("id")): title for title in titles if title.get("id")}
    for title_id, title in titles_by_id.items():
        write_json(docs_titles_dir / f"{title_id}.json", slim_title_detail(title), compact=True)
    for stale in docs_titles_dir.glob("*.json"):
        if stale.stem not in titles_by_id:
            stale.unlink()

    schema_dir = root / "schema"
    docs_schema_dir = root / "docs" / "schema"
    if schema_dir.exists():
        docs_schema_dir.mkdir(parents=True, exist_ok=True)
        for path in schema_dir.glob("*.schema.json"):
            dest = docs_schema_dir / path.name
            if dest.exists() and dest.read_bytes() == path.read_bytes():
                continue
            shutil.copy2(path, dest)

    return {"stats": stats, "fingerprint": fingerprint, "generated_at": generated_at}
