from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from primevideo_index.config import (
    BASE_URL,
    CHECKPOINT_EVERY,
    DEFAULT_BACKFILL_TITLES,
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_DAILY_TITLES,
    DEFAULT_READ_TIMEOUT,
    GAP_RETRY_DAYS,
    LANGUAGE_PROFILES,
    LISTING_SATURATION_PAGES,
    MAX_BROWSE_PAGES,
    MAX_LISTING_PAGES,
    ROBOTS_URL,
    SMOKE_TITLE_ID,
    Settings,
)
from primevideo_index.discover import (
    browse_next_url,
    extract_related_detail_ids,
    listing_links_from_payload,
    listing_region,
    listing_seed_paths,
    parse_listing_entities,
)
from primevideo_index.http_client import HttpClient, HttpError
from primevideo_index.hydration import HydrationError, extract_hydration, html_attrs
from primevideo_index.metadata import build_title_record, parse_detail_page
from primevideo_index.robots import RobotsPolicy
from primevideo_index.state import (
    listing_url_key,
    StateError,
    clear_gap_attempt,
    content_fingerprint,
    gap_retry_due,
    load_state,
    mark_first_seen,
    mark_gap_attempt,
    mark_listing_unavailable,
    push_recent,
    unavailable_retry_due,
    queue_title_refresh,
    save_state,
    utc_now,
)
from primevideo_index.merge_records import merge_title_record
from primevideo_index.store import export_outputs, write_json
from urllib.parse import parse_qs, urlparse

from primevideo_index.discover import absolute_url
from primevideo_index.textutil import listing_url, primevideo_detail_url


class PipelineError(RuntimeError):
    pass


def load_existing_titles(data_dir: Path) -> dict[str, dict[str, Any]]:
    from primevideo_index.release_store import load_local_full_titles

    return load_local_full_titles(data_dir / "titles")


def stored_episode_rows(title: dict[str, Any]) -> int:
    return sum(len(season.get("episodes") or []) for season in title.get("seasons") or [])


def title_has_gap(title: dict[str, Any]) -> bool:
    art = title.get("artwork") or {}
    if not (art.get("poster") or title.get("poster")):
        return True
    if title.get("type") == "MOVIE":
        return False
    declared = int(title.get("episode_count") or 0)
    return declared > stored_episode_rows(title)


def queue_catalog_gaps(
    state: dict[str, Any],
    existing: dict[str, dict[str, Any]],
    *,
    now: str | None = None,
    retry_days: int = GAP_RETRY_DAYS,
) -> list[str]:
    queued: list[str] = []
    stamp = now or utc_now()
    resolved = state.get("resolved_ids") or {}
    reverse: dict[str, str] = {}
    for listing_id, title_id in resolved.items():
        if title_id:
            reverse.setdefault(str(title_id), str(listing_id))
    for title_id, title in existing.items():
        tid = str(title_id)
        if not title_has_gap(title):
            clear_gap_attempt(state, tid)
            continue
        if not gap_retry_due(state, tid, now=stamp, days=retry_days):
            continue
        listing_id = reverse.get(tid) or tid
        queue_title_refresh(state, listing_id)
        mark_gap_attempt(state, tid, stamp)
        queued.append(tid)
    return queued


def sync_unavailable_ids(state: dict[str, Any], titles: list[dict[str, Any]]) -> None:
    unavailable = []
    reasons = dict(state.get("unavailable_reasons") or {})
    for title in titles:
        title_id = title.get("id")
        if title_id is None:
            continue
        if title.get("available", True):
            reasons.pop(str(title_id), None)
            continue
        unavailable.append(str(title_id))
        reasons.setdefault(str(title_id), "listing")
    state["unavailable_ids"] = sorted(set(unavailable))
    state["unavailable_reasons"] = reasons


class Indexer:
    def __init__(self, settings: Settings, client: HttpClient | None = None):
        self.settings = settings
        self.client = client or HttpClient(
            pause=settings.pause,
            connect_timeout=DEFAULT_CONNECT_TIMEOUT,
            read_timeout=DEFAULT_READ_TIMEOUT,
        )
        self.robots = RobotsPolicy()
        self._run_started = time.monotonic()
        minutes = float(getattr(settings, "time_budget_minutes", 0) or 0)
        self._deadline = None if minutes <= 0 else self._run_started + (minutes * 60.0)
        self.time_budget_hit = False
        self._page_cache: dict[str, str] = {}
        self._page_cache_lock = threading.Lock()
        self.marked_unavailable_ids: list[str] = []
        self.observed_region: str | None = None
        self.observed_rating_country: str | None = None
        self.shard_index = 0
        self.shard_count = 1
        self.shard_output: str | None = None
        self.shard_input: str | None = None
        self.seed_url: str | None = None

    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self._run_started)

    def budget_exceeded(self) -> bool:
        if self._deadline is None:
            return False
        if time.monotonic() >= self._deadline:
            self.time_budget_hit = True
            return True
        return False

    def load_robots(self) -> None:
        try:
            text = self.client.get_text(ROBOTS_URL, headers={"Accept-Language": "en-US,en;q=0.9"})
        except HttpError as exc:
            raise PipelineError(f"Unable to fetch robots.txt ({exc.status}).") from exc
        self.robots = RobotsPolicy.from_text(text)

    def fetch_html(self, url: str, *, language: str) -> str:
        if not self.robots.allowed(url):
            raise PipelineError(f"robots.txt disallows {url}")
        profile = LANGUAGE_PROFILES[language]
        with self._page_cache_lock:
            cached = self._page_cache.get(url)
            if cached is not None:
                return cached
        try:
            html = self.client.get_text(url, headers={"Accept-Language": profile["accept_language"]})
        except HttpError as exc:
            raise PipelineError(f"Unable to fetch {url} ({exc.status}).") from exc
        with self._page_cache_lock:
            self._page_cache[url] = html
            if len(self._page_cache) > 8:
                self._page_cache.clear()
                self._page_cache[url] = html
        return html

    def fetch_payload(self, url: str, *, language: str) -> tuple[dict[str, Any], dict[str, str]]:
        html = self.fetch_html(url, language=language)
        try:
            payload = extract_hydration(html)
        except HydrationError as exc:
            raise PipelineError(f"No hydration data on {url}: {exc}") from exc
        return payload, html_attrs(html)

    def smoke(self) -> dict[str, Any]:
        self.load_robots()
        listing_url_ar = listing_url("/storefront", language="ar")
        payload, attrs = self.fetch_payload(listing_url_ar, language="ar")
        entities = parse_listing_entities(payload)
        if not entities:
            raise PipelineError("Storefront hydration contained no catalog entities.")
        region = listing_region(payload)
        self.observed_region = region
        detail_id = SMOKE_TITLE_ID
        for entity in entities:
            if entity.get("type") == "MOVIE" and entity.get("listing_id"):
                detail_id = entity["listing_id"]
                break
        detail_payload, detail_attrs = self.fetch_payload(
            primevideo_detail_url(detail_id, language="ar"),
            language="ar",
        )
        detail = parse_detail_page(detail_payload, language="ar")
        if not detail.get("title") and not detail.get("compact_id"):
            raise PipelineError("Detail page hydration did not include a title record.")
        self.observed_rating_country = detail.get("rating_country")
        stats_path = self.settings.data_dir / "stats.json"
        previous_total = None
        if stats_path.exists():
            try:
                previous_total = json.loads(stats_path.read_text(encoding="utf-8")).get("total_titles")
            except (OSError, json.JSONDecodeError):
                previous_total = None
        return {
            "ok": True,
            "observed_region": region,
            "rating_country": detail.get("rating_country"),
            "html_lang": attrs.get("lang") or detail_attrs.get("lang"),
            "html_dir": attrs.get("dir") or detail_attrs.get("dir"),
            "listing_entities": len(entities),
            "smoke_title_id": detail.get("compact_id") or detail_id,
            "smoke_title": detail.get("parent_title") or detail.get("title"),
            "previous_total": previous_total,
        }

    def _remember_listing_artwork(self, state: dict[str, Any], entity: dict[str, Any], language: str) -> None:
        listing_id = str(entity.get("listing_id") or "")
        if not listing_id:
            return
        artwork_map = state.setdefault("listing_artwork", {})
        current = dict(artwork_map.get(listing_id) or {})
        images = entity.get("artwork") or {}
        if language == "ar":
            current["title_ar"] = entity.get("title") or current.get("title_ar")
            if images.get("poster"):
                current["poster"] = images.get("poster")
            if images.get("logo"):
                current["logo"] = images.get("logo")
            if images.get("backdrop"):
                current["backdrop"] = images.get("backdrop")
        else:
            current["title_en"] = entity.get("title") or current.get("title_en")
            current["artwork_en"] = images
        artwork_map[listing_id] = current

    def _seed_listing_urls(self) -> list[str]:
        urls: list[str] = []
        for path in listing_seed_paths():
            urls.append(listing_url(path, language="ar"))
            urls.append(listing_url(path, language="en"))
        return urls

    def _language_for_url(self, url: str) -> str:
        return "ar" if "/-/ar/" in url or "language=ar" in url else "en"

    def _listing_page_key(self, url: str) -> str:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if parsed.path.rstrip("/").endswith("/browse") or parsed.path.endswith("/browse"):
            ident = (query.get("paginationTargetId") or query.get("serviceToken") or [parsed.path])[0]
            return f"browse:{ident}"
        return parsed.path

    def discover(self, state: dict[str, Any], *, full: bool = True) -> dict[str, Any]:
        discovered: dict[str, dict[str, Any]] = dict(state.get("_discovered") or {})
        known_listing_ids = set(str(x) for x in state.get("listing_ids") or [])
        known_listing_ids.update(str(x) for x in (state.get("listing_artwork") or {}))
        for listing_id in known_listing_ids:
            discovered.setdefault(listing_id, {"listing_id": listing_id})
        pages_fetched = 0
        pending_urls = [str(x) for x in state.get("pending_listing_urls") or []]
        visited = set(str(x) for x in state.get("visited_listing_urls") or [])
        visited = {
            item if not item.startswith("http") else listing_url_key(item)
            for item in visited
        }
        if full and not pending_urls and not state.get("listing_discovery_complete"):
            pending_urls = self._seed_listing_urls()
        elif not full:
            # Daily mode refreshes the main listing surfaces and recently added rows.
            pending_urls = self._seed_listing_urls()
            visited = set()
            state["listing_discovery_complete"] = False

        page_counts: dict[str, int] = {}
        pages_since_new = int(state.get("listing_pages_since_new") or 0)
        listing_saturated = bool(state.get("listing_saturated"))
        while pending_urls:
            if self.budget_exceeded():
                break
            url = pending_urls.pop(0)
            url_key = listing_url_key(url)
            if url_key in visited or url in visited:
                continue
            language = self._language_for_url(url)
            try:
                payload, _attrs = self.fetch_payload(url, language=language)
            except PipelineError as exc:
                print(f"Skipping listing page {url}: {exc}", flush=True)
                visited.add(url_key)
                continue
            visited.add(url_key)
            pages_fetched += 1
            region = listing_region(payload)
            if region:
                self.observed_region = region
                state["observed_region"] = region
            for entity in parse_listing_entities(payload):
                listing_id = str(entity["listing_id"])
                current = discovered.get(listing_id) or {
                    "listing_id": listing_id,
                    "gti": entity.get("gti"),
                    "type": entity.get("type"),
                    "title_ar": None,
                    "title_en": None,
                    "synopsis_ar": None,
                    "synopsis_en": None,
                    "year": entity.get("year"),
                    "artwork_ar": {},
                    "artwork_en": {},
                }
                if language == "ar":
                    current["title_ar"] = entity.get("title") or current.get("title_ar")
                    current["synopsis_ar"] = entity.get("synopsis") or current.get("synopsis_ar")
                    current["artwork_ar"] = entity.get("artwork") or current.get("artwork_ar")
                else:
                    current["title_en"] = entity.get("title") or current.get("title_en")
                    current["synopsis_en"] = entity.get("synopsis") or current.get("synopsis_en")
                    current["artwork_en"] = entity.get("artwork") or current.get("artwork_en")
                current["gti"] = current.get("gti") or entity.get("gti")
                current["type"] = current.get("type") or entity.get("type")
                discovered[listing_id] = current
                self._remember_listing_artwork(state, entity, language)
            new_ids = set(discovered) - known_listing_ids
            if new_ids:
                known_listing_ids.update(new_ids)
                pages_since_new = 0
                listing_saturated = False
            else:
                pages_since_new += 1
                if pages_since_new >= LISTING_SATURATION_PAGES:
                    listing_saturated = True
            if listing_saturated:
                pending_urls = [item for item in pending_urls if "/browse" not in item]
            state["listing_pages_since_new"] = pages_since_new
            state["listing_saturated"] = listing_saturated
            next_urls = listing_links_from_payload(payload, language=language)
            browse_nxt = browse_next_url(payload, url)
            if browse_nxt and not listing_saturated:
                next_urls.append(browse_nxt)
            path_key = self._listing_page_key(url)
            page_counts[path_key] = page_counts.get(path_key, 0) + 1
            for nxt in next_urls:
                absolute = absolute_url(nxt) or nxt
                if listing_url_key(absolute) in visited or absolute in pending_urls:
                    continue
                nxt_key = self._listing_page_key(absolute)
                limit = MAX_BROWSE_PAGES if "/browse" in absolute else MAX_LISTING_PAGES
                if page_counts.get(nxt_key, 0) >= limit:
                    continue
                if listing_saturated and "/browse" in absolute:
                    continue
                pending_urls.append(absolute)
            state["pending_listing_urls"] = pending_urls
            state["visited_listing_urls"] = sorted(visited)
            if pages_fetched % 8 == 0:
                save_state(self.settings.data_dir / "state.json", state)
                print(
                    f"Discovery pages {pages_fetched}, queued {len(pending_urls)}, titles {len(discovered)}",
                    flush=True,
                )

        listing_complete = not pending_urls and not self.time_budget_hit
        state["pending_listing_urls"] = pending_urls
        state["visited_listing_urls"] = sorted(visited)
        state["listing_discovery_complete"] = listing_complete

        previous = set(str(x) for x in state.get("listing_ids") or [])
        current_ids = set(discovered) | previous
        added = sorted(set(discovered) - previous)
        removed = sorted(previous - set(discovered)) if previous and listing_complete and full else []
        pending = [str(x) for x in state.get("pending_index_ids") or []]
        resolved = state.get("resolved_ids") or {}
        for listing_id in sorted(discovered):
            if listing_id not in pending and not resolved.get(listing_id):
                pending.append(listing_id)
        state["pending_index_ids"] = list(dict.fromkeys(pending))
        state["listing_ids"] = sorted(current_ids)
        state["discovery_complete"] = listing_complete and not pending
        state["_discovered"] = discovered
        save_state(self.settings.data_dir / "state.json", state)
        return {
            "added": added,
            "removed": removed,
            "discovered": discovered,
            "pages_fetched": pages_fetched,
            "complete": listing_complete,
            "queued_listing_urls": len(pending_urls),
        }

    def _fetch_detail(self, listing_id: str, language: str) -> tuple[dict[str, Any] | None, list[str]]:
        url = primevideo_detail_url(listing_id, language=language)
        try:
            payload, _attrs = self.fetch_payload(url, language=language)
        except PipelineError as exc:
            print(f"Unable to fetch detail {listing_id} ({language}): {exc}", flush=True)
            return None, []
        try:
            return parse_detail_page(payload, language=language), extract_related_detail_ids(payload)
        except Exception as exc:  # noqa: BLE001
            print(f"Unable to parse detail {listing_id} ({language}): {exc}", flush=True)
            return None, []

    def index_one(
        self,
        listing_id: str,
        listing: dict[str, Any] | None,
        known_ids: set[str] | None = None,
    ) -> dict[str, Any] | None:
        detail_en, related_en = self._fetch_detail(listing_id, "en")
        canonical = str((detail_en or {}).get("compact_id") or (detail_en or {}).get("id") or "")
        if canonical and known_ids and canonical in known_ids and canonical != listing_id:
            return {
                "id": canonical,
                "_alias_only": True,
                "_related_ids": related_en,
                "listing_ids": [listing_id, canonical],
            }
        detail_ar, related_ar = self._fetch_detail(listing_id, "ar")
        primary = detail_ar or detail_en
        if not primary:
            return None
        related = list(dict.fromkeys(related_ar + related_en))
        if primary.get("rating_country"):
            self.observed_rating_country = primary.get("rating_country")
        season_pages: list[dict[str, Any]] = []
        if primary.get("type") != "MOVIE" and self.settings.with_episodes:
            season_rows = primary.get("seasons") or []
            if not season_rows:
                season_pages.append({"ar": detail_ar or {}, "en": detail_en or {}})
            for row in season_rows:
                compact = row.get("compact_id")
                if compact:
                    related.append(str(compact))
                if not compact:
                    continue
                if compact == (detail_ar or {}).get("compact_id") or compact == listing_id:
                    season_pages.append({"ar": detail_ar or {}, "en": detail_en or {}})
                    continue
                season_ar, season_related_ar = self._fetch_detail(str(compact), "ar")
                season_en, season_related_en = self._fetch_detail(str(compact), "en")
                related.extend(season_related_ar)
                related.extend(season_related_en)
                season_pages.append({"ar": season_ar or {}, "en": season_en or {}})
        elif primary.get("type") != "MOVIE":
            season_pages.append({"ar": detail_ar or {}, "en": detail_en or {}})
        listing = dict(listing or {})
        listing.setdefault("listing_id", listing_id)
        record = build_title_record(
            listing=listing,
            detail_ar=detail_ar,
            detail_en=detail_en,
            season_pages=season_pages or None,
        )
        if record is not None:
            record["_related_ids"] = list(dict.fromkeys(str(x) for x in related if x))
        return record

    def index_pending(
        self,
        state: dict[str, Any],
        existing: dict[str, dict[str, Any]],
        discovered: dict[str, dict[str, Any]],
        limit: int | None,
    ) -> list[str]:
        pending = [str(x) for x in state.get("pending_index_ids") or []]
        listing_priority = set(str(x) for x in state.get("listing_ids") or [])
        listing_priority.update(str(x) for x in (state.get("listing_artwork") or {}))
        # Finish titles found on listing pages before related-title BFS ids.
        pending.sort(
            key=lambda item: (
                0 if item in listing_priority else 1,
                0 if len(item) >= 20 else 1,
                item,
            )
        )
        selected: list[str] = []
        remaining: list[str] = []
        resolved = state.setdefault("resolved_ids", {})
        already_canonical = {str(v) for v in resolved.values() if v}

        for listing_id in pending:
            canonical = resolved.get(listing_id)
            if canonical and canonical in existing:
                # Alias or season of a title already stored. Do not refetch it.
                continue
            if not unavailable_retry_due(state, listing_id):
                remaining.append(listing_id)
                continue
            if limit is not None and len(selected) >= limit:
                remaining.append(listing_id)
                continue
            selected.append(listing_id)

        workers = max(1, int(self.settings.workers or 1))
        indexed_now: list[str] = []
        titles_dir = self.settings.data_dir / "titles"
        titles_dir.mkdir(parents=True, exist_ok=True)
        titles_meta = state.setdefault("titles", {})

        def _fetch(listing_id: str) -> tuple[str, dict[str, Any] | None, Exception | None]:
            listing = discovered.get(listing_id) or (state.get("listing_artwork") or {}).get(listing_id) or {}
            if "listing_id" not in listing:
                listing = {"listing_id": listing_id, **listing}
            known_ids = set(existing)
            try:
                return listing_id, self.index_one(listing_id, listing, known_ids=known_ids), None
            except Exception as exc:  # noqa: BLE001
                return listing_id, None, exc

        wave_size = max(workers, CHECKPOINT_EVERY)
        stopped_for_budget = False
        for wave_start in range(0, len(selected), wave_size):
            if self.budget_exceeded():
                print("Stopped title indexing because the time budget was reached.", flush=True)
                remaining.extend(selected[wave_start:])
                stopped_for_budget = True
                break
            wave = selected[wave_start : wave_start + wave_size]
            if workers == 1 or len(wave) <= 1:
                results = [_fetch(listing_id) for listing_id in wave]
            else:
                results = []
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    future_map = {pool.submit(_fetch, listing_id): listing_id for listing_id in wave}
                    for future in as_completed(future_map):
                        results.append(future.result())
            failed: set[str] = set()
            fetched: dict[str, dict[str, Any] | None] = {}
            for listing_id, record, error in results:
                if error is not None:
                    print(f"Unable to index {listing_id}: {error}", flush=True)
                    failed.add(listing_id)
                else:
                    fetched[listing_id] = record

            for listing_id in wave:
                if listing_id in failed:
                    remaining.append(listing_id)
                    continue
                record = fetched.get(listing_id)
                now = utc_now()
                if record is None:
                    mark_listing_unavailable(state, listing_id, now)
                    remaining.append(listing_id)
                    continue
                title_id = str(record["id"])
                if record.get("_alias_only"):
                    resolved[listing_id] = title_id
                    resolved[title_id] = title_id
                    related_ids = [str(x) for x in record.get("_related_ids") or []]
                    pending_now = [str(x) for x in state.get("pending_index_ids") or []]
                    for related_id in related_ids:
                        if len(related_id) < 20 or related_id in {listing_id, title_id}:
                            continue
                        if resolved.get(related_id) or related_id in pending_now or related_id in remaining:
                            continue
                        pending_now.append(related_id)
                        remaining.append(related_id)
                    state["pending_index_ids"] = pending_now
                    indexed_now.append(title_id)
                    continue
                previous = existing.get(title_id)
                first_seen = mark_first_seen(state, title_id, now)
                record["first_seen"] = first_seen
                record["last_seen"] = now
                record["removed_at"] = None
                record["available"] = True
                if previous is None:
                    push_recent(
                        state,
                        {
                            "id": title_id,
                            "kind": "title",
                            "type": record.get("type"),
                            "title_ar": record.get("title_ar"),
                            "title_en": record.get("title_en"),
                            "detected_at": now,
                            "message_ar": "عنوان جديد أُضيف إلى الفهرس",
                        },
                    )
                    for season in record.get("seasons") or []:
                        for episode in season.get("episodes") or []:
                            if not episode.get("first_seen"):
                                episode["first_seen"] = first_seen
                else:
                    old_seasons = {str(s.get("id")) for s in previous.get("seasons") or [] if s.get("id")}
                    new_seasons = {str(s.get("id")) for s in record.get("seasons") or [] if s.get("id")}
                    for season_id in sorted(new_seasons - old_seasons):
                        push_recent(
                            state,
                            {
                                "id": title_id,
                                "kind": "season",
                                "season_id": season_id,
                                "title_ar": record.get("title_ar"),
                                "detected_at": now,
                                "message_ar": "موسم جديد",
                            },
                        )
                    old_eps = {
                        str(ep.get("id")): ep
                        for season in previous.get("seasons") or []
                        for ep in season.get("episodes") or []
                        if ep.get("id")
                    }
                    for season in record.get("seasons") or []:
                        for episode in season.get("episodes") or []:
                            eid = str(episode.get("id"))
                            previous_episode = old_eps.get(eid)
                            if previous_episode is None:
                                episode["first_seen"] = now
                                push_recent(
                                    state,
                                    {
                                        "id": title_id,
                                        "kind": "episode",
                                        "episode_id": eid,
                                        "title_ar": record.get("title_ar"),
                                        "episode_title": episode.get("title_ar"),
                                        "detected_at": now,
                                        "message_ar": "حلقة جديدة",
                                    },
                                )
                            else:
                                episode["first_seen"] = (
                                    previous_episode.get("first_seen") or previous.get("first_seen") or now
                                )
                related_ids = [str(x) for x in record.pop("_related_ids", []) or []]
                existing[title_id] = record
                resolved[listing_id] = title_id
                pending_now = [str(x) for x in state.get("pending_index_ids") or []]
                new_related = 0
                for related_id in related_ids:
                    if related_id == listing_id or related_id == title_id:
                        continue
                    if len(related_id) < 20:
                        continue
                    if resolved.get(related_id) or related_id in pending_now or related_id in remaining:
                        continue
                    pending_now.append(related_id)
                    remaining.append(related_id)
                    new_related += 1
                state["pending_index_ids"] = pending_now
                if new_related:
                    print(f"BFS queued {new_related} related ids from {title_id}", flush=True)
                for alias in record.get("listing_ids") or []:
                    resolved[str(alias)] = title_id
                for season in record.get("seasons") or []:
                    if season.get("id"):
                        resolved[str(season["id"])] = title_id
                titles_meta[title_id] = {
                    "id": title_id,
                    "type": record.get("type"),
                    "title": record.get("title_ar") or record.get("title_en"),
                    "listing_ids": record.get("listing_ids") or [listing_id],
                    "indexed": True,
                }
                if title_has_gap(record):
                    mark_gap_attempt(state, title_id, now)
                else:
                    clear_gap_attempt(state, title_id)
                write_json(titles_dir / f"{title_id}.json", record, compact=True)
                indexed_now.append(title_id)
                already_canonical.add(title_id)

            unprocessed = selected[wave_start + len(wave) :]
            state["pending_index_ids"] = list(
                dict.fromkeys(
                    remaining
                    + unprocessed
                    + [lid for lid in (state.get("pending_index_ids") or []) if lid not in selected]
                )
            )
            save_state(self.settings.data_dir / "state.json", state)
            print(
                f"Indexed {len(indexed_now)} titles this run; stored total {len(existing)}",
                flush=True,
            )

        leftover = remaining + [
            lid for lid in selected if not (resolved.get(lid) and resolved.get(lid) in existing)
        ]
        if stopped_for_budget:
            leftover = list(dict.fromkeys(leftover + remaining))
        # Drop listing ids that already resolved to a stored title.
        leftover = [
            lid
            for lid in dict.fromkeys(leftover + [lid for lid in pending if lid not in selected])
            if not (resolved.get(lid) and resolved.get(lid) in existing)
        ]
        state["pending_index_ids"] = leftover
        save_state(self.settings.data_dir / "state.json", state)
        return indexed_now

    def mark_removed_titles(
        self,
        state: dict[str, Any],
        existing: dict[str, dict[str, Any]],
        removed_ids: list[str],
        current_ids: set[str],
    ) -> None:
        if not removed_ids:
            return
        resolved = state.get("resolved_ids") or {}
        now = utc_now()
        affected: set[str] = set()
        for listing_id in removed_ids:
            title_id = resolved.get(listing_id)
            if title_id:
                affected.add(str(title_id))
        current_canonical = {resolved.get(lid) for lid in current_ids if resolved.get(lid)}
        for title_id in affected:
            if title_id in current_canonical:
                continue
            record = existing.get(title_id)
            if not record:
                continue
            record["available"] = False
            record["removed_at"] = record.get("removed_at") or now
            existing[title_id] = record
            unavailable = set(str(x) for x in state.get("unavailable_ids") or [])
            unavailable.add(title_id)
            state["unavailable_ids"] = sorted(unavailable)
            reasons = dict(state.get("unavailable_reasons") or {})
            reasons[title_id] = "listing"
            state["unavailable_reasons"] = reasons
            push_recent(
                state,
                {
                    "id": title_id,
                    "kind": "unavailable",
                    "title_ar": record.get("title_ar"),
                    "detected_at": now,
                    "message_ar": "العنوان لم يعد ظاهراً في صفحات التصفح العامة",
                },
            )
            if title_id not in self.marked_unavailable_ids:
                self.marked_unavailable_ids.append(title_id)

    def run(self) -> dict[str, Any]:
        mode = self.settings.mode
        if mode == "smoke":
            result = self.smoke()
            result["mode"] = "smoke"
            return result
        if mode == "import-seeds":
            return self.import_seeds()
        if mode == "restore-titles":
            return self.restore_titles()
        if mode == "verify-release":
            return self.verify_release()
        if mode == "build-pages":
            return self.build_pages()
        if mode in {"shard", "merge-shards", "arabic-shard", "merge-arabic", "backfill", "daily", "auto", "export"}:
            self.restore_titles()
        if mode == "shard":
            return self.run_shard()
        if mode == "merge-shards":
            return self.merge_shards()
        if mode == "arabic-shard":
            return self.run_arabic_shard()
        if mode == "merge-arabic":
            return self.merge_arabic_shards()

        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            state = load_state(self.settings.data_dir / "state.json")
        except StateError as exc:
            raise PipelineError(str(exc)) from exc
        existing = load_existing_titles(self.settings.data_dir)
        resolved = state.setdefault("resolved_ids", {})
        titles_meta = state.setdefault("titles", {})
        for title_id, record in existing.items():
            titles_meta[title_id] = {
                "id": title_id,
                "type": record.get("type"),
                "title": record.get("title_ar") or record.get("title_en"),
                "listing_ids": record.get("listing_ids") or [title_id],
                "indexed": True,
            }
            resolved[title_id] = title_id
            for alias in record.get("listing_ids") or []:
                resolved[str(alias)] = title_id
            for season in record.get("seasons") or []:
                if season.get("id"):
                    resolved[str(season["id"])] = title_id
                for episode in season.get("episodes") or []:
                    if episode.get("id"):
                        resolved[str(episode["id"])] = title_id
        state["pending_index_ids"] = [
            listing_id
            for listing_id in (state.get("pending_index_ids") or [])
            if not (resolved.get(str(listing_id)) and resolved.get(str(listing_id)) in existing)
        ]
        episode_ids = []
        for record in existing.values():
            for season in record.get("seasons") or []:
                for episode in season.get("episodes") or []:
                    if episode.get("id"):
                        episode_ids.append(str(episode["id"]))
        state["_episode_ids"] = episode_ids
        previous_fingerprint = state.get("fingerprint")
        episodes_before = sum(int(title.get("episode_count") or 0) for title in existing.values())
        unavailable_before = set(str(x) for x in state.get("unavailable_ids") or [])

        if mode == "export":
            titles = list(existing.values())
            sync_unavailable_ids(state, titles)
            exported = export_outputs(
                data_dir=self.settings.data_dir,
                docs_data_dir=self.settings.docs_data_dir,
                root=self.settings.root,
                titles=titles,
                state=state,
            )
            episodes_after = sum(int(title.get("episode_count") or 0) for title in titles)
            return {
                "mode": "export",
                "titles": len(titles),
                "indexed_titles": 0,
                "episodes_before": episodes_before,
                "episodes_after": episodes_after,
                "marked_unavailable": 0,
                "elapsed_seconds": round(self.elapsed_seconds(), 1),
                "time_budget_hit": False,
                "changed": exported["fingerprint"] != previous_fingerprint,
                "fingerprint": exported["fingerprint"],
                "stats": exported["stats"],
                "observed_region": state.get("observed_region"),
            }

        smoke = self.smoke()
        if mode == "auto":
            listing_done = bool(state.get("listing_discovery_complete"))
            pending_left = bool(state.get("pending_index_ids") or state.get("pending_listing_urls"))
            mode = "daily" if listing_done and state.get("discovery_complete") and not pending_left else "backfill"
            print(f"Auto mode selected: {mode}", flush=True)

        indexed: list[str] = []
        discovered_info: dict[str, Any] = {"added": [], "removed": [], "discovered": {}, "pages_fetched": 0}
        rounds = list(state.get("bfs_rounds") or [])
        indexed_budget = None if self.settings.max_titles == 0 else (
            self.settings.max_titles or (DEFAULT_DAILY_TITLES if mode == "daily" else DEFAULT_BACKFILL_TITLES)
        )

        while True:
            discovered_info = self.discover(state, full=(mode != "daily"))
            discovered = discovered_info.get("discovered") or {}
            if mode == "daily":
                queue_catalog_gaps(state, existing)
                pending = [str(x) for x in state.get("pending_index_ids") or []]
                for listing_id in discovered_info.get("added") or []:
                    if listing_id not in pending:
                        pending.append(listing_id)
                state["pending_index_ids"] = pending

            before_pending = len(state.get("pending_index_ids") or [])
            remaining_limit = None if indexed_budget is None else max(indexed_budget - len(indexed), 0)
            if remaining_limit == 0:
                break
            batch = self.index_pending(state, existing, discovered, limit=remaining_limit)
            indexed.extend(batch)
            after_pending = len(state.get("pending_index_ids") or [])
            rounds.append(
                {
                    "indexed": len(batch),
                    "pending_before": before_pending,
                    "pending_after": after_pending,
                    "new_ids": max(after_pending - max(before_pending - len(batch), 0), 0),
                    "listing_ids": len(state.get("listing_ids") or []),
                }
            )
            state["bfs_rounds"] = rounds[-40:]
            state["last_round_new_ids"] = rounds[-1]["new_ids"]
            print(
                f"BFS round: indexed {len(batch)}, pending {after_pending}, listing ids {rounds[-1]['listing_ids']}",
                flush=True,
            )
            if self.budget_exceeded():
                break
            if indexed_budget is not None and len(indexed) >= indexed_budget:
                break
            listing_done = bool(state.get("listing_discovery_complete"))
            if listing_done and not (state.get("pending_index_ids") or []):
                break
            if not batch and listing_done:
                break
            if mode == "daily":
                break

        discovered = discovered_info.get("discovered") or {}
        self.mark_removed_titles(
            state,
            existing,
            discovered_info.get("removed") or [],
            set(discovered),
        )
        state.pop("_discovered", None)
        state["discovery_complete"] = bool(state.get("listing_discovery_complete")) and not (
            state.get("pending_index_ids") or state.get("pending_listing_urls")
        )
        if self.observed_region:
            state["observed_region"] = self.observed_region
        if self.observed_rating_country:
            state["observed_rating_country"] = self.observed_rating_country

        titles = list(existing.values())
        sync_unavailable_ids(state, titles)
        exported = export_outputs(
            data_dir=self.settings.data_dir,
            docs_data_dir=self.settings.docs_data_dir,
            root=self.settings.root,
            titles=titles,
            state=state,
        )
        save_state(self.settings.data_dir / "state.json", state)
        unavailable_after = set(str(x) for x in state.get("unavailable_ids") or [])
        marked_unavailable = len(
            set(self.marked_unavailable_ids) | (unavailable_after - unavailable_before)
        )
        episodes_after = sum(int(title.get("episode_count") or 0) for title in titles)
        changed = exported["fingerprint"] != previous_fingerprint or bool(indexed) or bool(
            discovered_info.get("added")
        )
        return {
            "mode": mode,
            "smoke": smoke,
            "indexed_titles": len(indexed),
            "titles": len(titles),
            "pending_index": len(state.get("pending_index_ids") or []),
            "discovery_complete": bool(state.get("discovery_complete")),
            "added_listing_ids": len(discovered_info.get("added") or []),
            "removed_listing_ids": len(discovered_info.get("removed") or []),
            "pages_fetched": discovered_info.get("pages_fetched"),
            "episodes_before": episodes_before,
            "episodes_after": episodes_after,
            "marked_unavailable": marked_unavailable,
            "elapsed_seconds": round(self.elapsed_seconds(), 1),
            "time_budget_hit": bool(self.time_budget_hit),
            "changed": changed,
            "fingerprint": exported["fingerprint"] or content_fingerprint(titles),
            "stats": exported["stats"],
            "observed_region": state.get("observed_region") or smoke.get("observed_region"),
            "rating_country": state.get("observed_rating_country") or smoke.get("rating_country"),
        }

    def restore_titles(self) -> dict[str, Any]:
        from primevideo_index.release_store import RestoreError, ensure_full_titles

        try:
            result = ensure_full_titles(self.settings.data_dir)
            from primevideo_index.bulk_store import ensure_working_dataset

            result["working"] = ensure_working_dataset(self.settings.data_dir)
        except RestoreError as exc:
            raise PipelineError(str(exc)) from exc
        result["mode"] = "restore-titles"
        return result

    def build_pages(self) -> dict[str, Any]:
        from primevideo_index.store import build_dashboard_data

        self.restore_titles()
        titles = list(load_existing_titles(self.settings.data_dir).values())
        if not titles:
            raise PipelineError("Refusing to build dashboard data without restored title records.")
        try:
            result = build_dashboard_data(
                data_dir=self.settings.data_dir,
                docs_data_dir=self.settings.docs_data_dir,
                titles=titles,
            )
        except RuntimeError as exc:
            raise PipelineError(str(exc)) from exc
        result["mode"] = "build-pages"
        return result

    def verify_release(self) -> dict[str, Any]:
        from primevideo_index.release_store import RestoreError, verify_remote_release

        try:
            result = verify_remote_release(self.settings.data_dir / "release")
        except RestoreError as exc:
            raise PipelineError(str(exc)) from exc
        result["mode"] = "verify-release"
        return result

    def import_seeds(self) -> dict[str, Any]:
        from primevideo_index.seeds import SEED_INDEX_URL, SeedImportError, extract_seed_ids, fetch_seed_payload, import_seed_ids

        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.restore_titles()
        state = load_state(self.settings.data_dir / "state.json")
        url = self.seed_url or SEED_INDEX_URL
        try:
            payload = fetch_seed_payload(url)
        except SeedImportError as exc:
            raise PipelineError(str(exc)) from exc
        seed_ids = extract_seed_ids(payload)
        if not seed_ids:
            raise PipelineError("Seed id list contained no usable Prime Video ids.")
        result = import_seed_ids(state, seed_ids, source_url=url)
        save_state(self.settings.data_dir / "state.json", state)
        result["mode"] = "import-seeds"
        return result

    def run_shard(self) -> dict[str, Any]:
        output = Path(self.shard_output or (self.settings.root / "shard-output"))
        titles_out = output / "titles"
        titles_out.mkdir(parents=True, exist_ok=True)
        self.load_robots()
        state = load_state(self.settings.data_dir / "state.json")
        existing = load_existing_titles(self.settings.data_dir)
        pending = [str(x) for x in state.get("pending_index_ids") or []]
        shard_count = max(1, int(self.shard_count or 1))
        shard_index = int(self.shard_index or 0)
        assigned = [pid for offset, pid in enumerate(pending) if offset % shard_count == shard_index]
        resolved = dict(state.get("resolved_ids") or {})
        report_path = output / "shard-result.json"
        report = {
            "shard_index": shard_index,
            "shard_count": shard_count,
            "assigned": len(assigned),
            "resolved": {},
            "failed": {},
            "retryable": {},
            "leftover": [],
            "indexed_titles": [],
            "related_ids": [],
        }
        if report_path.exists():
            try:
                previous_report = json.loads(report_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                previous_report = {}
            if isinstance(previous_report, dict):
                report["resolved"].update(previous_report.get("resolved") or {})
                report["indexed_titles"].extend(previous_report.get("indexed_titles") or [])
                report["related_ids"].extend(previous_report.get("related_ids") or [])
                resolved.update({str(k): str(v) for k, v in (previous_report.get("resolved") or {}).items()})
        done = set(report["resolved"])

        def checkpoint() -> None:
            report["time_budget_hit"] = bool(self.time_budget_hit)
            report["elapsed_seconds"] = round(self.elapsed_seconds(), 1)
            write_json(report_path, report, compact=True)

        for listing_id in assigned:
            if listing_id in done:
                continue
            if self.budget_exceeded():
                report["leftover"].append(listing_id)
                continue
            canonical = resolved.get(listing_id)
            if canonical and (canonical in existing or (titles_out / f"{canonical}.json").exists()):
                report["resolved"][listing_id] = canonical
                done.add(listing_id)
                checkpoint()
                continue
            listing = (state.get("listing_artwork") or {}).get(listing_id) or {"listing_id": listing_id}
            try:
                record = self.index_one(listing_id, listing, known_ids=set(existing))
            except Exception as exc:  # noqa: BLE001
                report["retryable"][listing_id] = str(exc)
                report["leftover"].append(listing_id)
                checkpoint()
                continue
            if record is None:
                # Status 0 and other fetch misses stay retryable for the next run.
                report["retryable"][listing_id] = "detail page unavailable"
                report["leftover"].append(listing_id)
                checkpoint()
                continue
            title_id = str(record["id"])
            related = [str(x) for x in record.pop("_related_ids", []) or []]
            alias_only = bool(record.pop("_alias_only", False))
            report["resolved"][listing_id] = title_id
            resolved[listing_id] = title_id
            resolved[title_id] = title_id
            if alias_only:
                done.add(listing_id)
                checkpoint()
                continue
            now = utc_now()
            previous = existing.get(title_id)
            record["first_seen"] = (previous or {}).get("first_seen") or now
            record["last_seen"] = now
            record["available"] = True
            record["removed_at"] = None
            for alias in record.get("listing_ids") or []:
                resolved[str(alias)] = title_id
                report["resolved"][str(alias)] = title_id
            for season in record.get("seasons") or []:
                if season.get("id"):
                    resolved[str(season["id"])] = title_id
            write_json(titles_out / f"{title_id}.json", record, compact=True)
            existing[title_id] = record
            report["indexed_titles"].append(title_id)
            done.add(listing_id)
            for related_id in related:
                if len(related_id) >= 20 and related_id not in report["related_ids"]:
                    report["related_ids"].append(related_id)
            with self._page_cache_lock:
                self._page_cache.clear()
            checkpoint()
        checkpoint()
        report["mode"] = "shard"
        return report

    def run_arabic_shard(self) -> dict[str, Any]:
        from primevideo_index.arabic import apply_arabic_detail, needs_arabic_enrichment, shard_for_title

        output = Path(self.shard_output or (self.settings.root / "shard-output"))
        titles_out = output / "titles"
        titles_out.mkdir(parents=True, exist_ok=True)
        self.load_robots()
        existing = load_existing_titles(self.settings.data_dir)
        shard_count = max(1, int(self.shard_count or 1))
        shard_index = int(self.shard_index or 0)
        assigned = [
            title_id
            for title_id, record in sorted(existing.items())
            if shard_for_title(title_id, shard_count) == shard_index
            and needs_arabic_enrichment(record, recheck=self.settings.recheck_arabic)
        ]
        if self.settings.max_titles:
            assigned = assigned[: int(self.settings.max_titles)]
        report_path = output / "shard-result.json"
        report = {
            "shard_index": shard_index,
            "shard_count": shard_count,
            "assigned": len(assigned),
            "completed": [],
            "failed": {},
            "leftover": [],
            "arabic_titles": 0,
        }
        if report_path.exists():
            try:
                previous = json.loads(report_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                previous = {}
            if isinstance(previous, dict):
                report["completed"].extend(str(item) for item in previous.get("completed") or [])
                report["arabic_titles"] = int(previous.get("arabic_titles") or 0)
        done = set(report["completed"])

        def checkpoint() -> None:
            report["time_budget_hit"] = bool(self.time_budget_hit)
            report["elapsed_seconds"] = round(self.elapsed_seconds(), 1)
            write_json(report_path, report, compact=True)

        for title_id in assigned:
            if title_id in done or (titles_out / f"{title_id}.json").exists():
                if title_id not in done:
                    report["completed"].append(title_id)
                    done.add(title_id)
                continue
            if self.budget_exceeded():
                report["leftover"].append(title_id)
                continue
            detail, _related = self._fetch_detail(title_id, "ar")
            if detail is None:
                report["failed"][title_id] = "arabic detail unavailable"
                report["leftover"].append(title_id)
                checkpoint()
                continue
            updated = apply_arabic_detail(existing[title_id], detail)
            write_json(titles_out / f"{title_id}.json", updated, compact=True)
            report["completed"].append(title_id)
            done.add(title_id)
            if updated.get("title_ar"):
                report["arabic_titles"] += 1
            with self._page_cache_lock:
                self._page_cache.clear()
            checkpoint()
        checkpoint()
        report["mode"] = "arabic-shard"
        report["completed_count"] = len(report["completed"])
        return report

    def merge_arabic_shards(self) -> dict[str, Any]:
        source = Path(self.shard_input or (self.settings.root / "shard-input"))
        if not source.exists():
            raise PipelineError(f"Shard input directory does not exist: {source}")
        state = load_state(self.settings.data_dir / "state.json")
        existing = load_existing_titles(self.settings.data_dir)
        titles_dir = self.settings.data_dir / "titles"
        titles_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        leftover = 0
        for result_path in sorted(source.rglob("shard-result.json")):
            report = json.loads(result_path.read_text(encoding="utf-8"))
            leftover += len(report.get("leftover") or [])
            shard_titles = result_path.parent / "titles"
            if not shard_titles.exists():
                continue
            for title_path in shard_titles.glob("*.json"):
                record = json.loads(title_path.read_text(encoding="utf-8"))
                title_id = str(record.get("id") or title_path.stem)
                merged = merge_title_record(existing.get(title_id), record)
                existing[title_id] = merged
                write_json(titles_dir / f"{title_id}.json", merged, compact=True)
                copied += 1
        titles = list(existing.values())
        exported = export_outputs(
            data_dir=self.settings.data_dir,
            docs_data_dir=self.settings.docs_data_dir,
            root=self.settings.root,
            titles=titles,
            state=state,
        )
        save_state(self.settings.data_dir / "state.json", state)
        return {
            "mode": "merge-arabic",
            "copied_titles": copied,
            "leftover": leftover,
            "titles": len(titles),
            "stats": exported["stats"],
            "fingerprint": exported["fingerprint"],
        }

    def merge_shards(self) -> dict[str, Any]:
        source = Path(self.shard_input or (self.settings.root / "shard-input"))
        if not source.exists():
            raise PipelineError(f"Shard input directory does not exist: {source}")
        state = load_state(self.settings.data_dir / "state.json")
        existing = load_existing_titles(self.settings.data_dir)
        titles_dir = self.settings.data_dir / "titles"
        titles_dir.mkdir(parents=True, exist_ok=True)
        known_before = set(existing)
        resolved = state.setdefault("resolved_ids", {})
        related_ids: list[str] = []
        failed: dict[str, str] = {}
        leftover: list[str] = []
        copied = 0
        for result_path in sorted(source.rglob("shard-result.json")):
            report = json.loads(result_path.read_text(encoding="utf-8"))
            shard_titles = result_path.parent / "titles"
            if shard_titles.exists():
                for title_path in shard_titles.glob("*.json"):
                    record = json.loads(title_path.read_text(encoding="utf-8"))
                    title_id = str(record.get("id") or title_path.stem)
                    previous = existing.get(title_id)
                    record = merge_title_record(previous, record)
                    existing[title_id] = record
                    copied += 1
                    now = utc_now()
                    if title_id not in known_before:
                        record["first_seen"] = mark_first_seen(state, title_id, record.get("first_seen") or now)
                        push_recent(
                            state,
                            {
                                "id": title_id,
                                "kind": "title",
                                "type": record.get("type"),
                                "title_ar": record.get("title_ar"),
                                "title_en": record.get("title_en"),
                                "detected_at": now,
                                "message_ar": "عنوان جديد أُضيف إلى الفهرس",
                            },
                        )
                        known_before.add(title_id)
                    else:
                        record["first_seen"] = mark_first_seen(
                            state,
                            title_id,
                            record.get("first_seen") or (previous or {}).get("first_seen") or now,
                        )
                    write_json(titles_dir / f"{title_id}.json", record, compact=True)
            for listing_id, title_id in (report.get("resolved") or {}).items():
                resolved[str(listing_id)] = str(title_id)
            for listing_id, reason in (report.get("failed") or {}).items():
                failed[str(listing_id)] = str(reason)
            leftover.extend(str(x) for x in report.get("leftover") or [])
            leftover.extend(str(x) for x in (report.get("retryable") or {}))
            related_ids.extend(str(x) for x in report.get("related_ids") or [])

        for title_id, record in existing.items():
            for season in record.get("seasons") or []:
                if season.get("id"):
                    resolved[str(season["id"])] = title_id
                for episode in season.get("episodes") or []:
                    if episode.get("id"):
                        resolved[str(episode["id"])] = title_id
        pending = []
        seen = set()
        for listing_id in list(state.get("pending_index_ids") or []) + related_ids + leftover:
            listing_id = str(listing_id)
            if listing_id in seen:
                continue
            seen.add(listing_id)
            canonical = resolved.get(listing_id)
            if canonical and canonical in existing:
                continue
            pending.append(listing_id)
        state["pending_index_ids"] = pending
        state["resolved_ids"] = resolved
        seed_ids = [str(x) for x in state.get("seed_ids") or []]
        seed_source = state.get("seed_source") or {}
        resolved_seeds = sum(1 for seed_id in seed_ids if resolved.get(seed_id) in existing)
        failed_seeds = sum(1 for seed_id in seed_ids if seed_id in failed and resolved.get(seed_id) not in existing)
        state["seed_results"] = {
            "updated_at": utc_now(),
            "copied_titles": copied,
            "failed_ids": len(failed),
            "pending_after_merge": len(pending),
            "seed_resolved": resolved_seeds,
            "seed_failed": failed_seeds,
            "failures": dict(list(failed.items())[:200]),
        }
        titles_meta = state.setdefault("titles", {})
        for title_id, record in existing.items():
            titles_meta[title_id] = {
                "id": title_id,
                "type": record.get("type"),
                "title": record.get("title_ar") or record.get("title_en"),
                "listing_ids": record.get("listing_ids") or [title_id],
                "indexed": True,
            }
            if title_id not in (state.get("first_seen") or {}):
                mark_first_seen(state, title_id, record.get("first_seen") or utc_now())
        titles = list(existing.values())
        sync_unavailable_ids(state, titles)
        exported = export_outputs(
            data_dir=self.settings.data_dir,
            docs_data_dir=self.settings.docs_data_dir,
            root=self.settings.root,
            titles=titles,
            state=state,
        )
        state["discovery_complete"] = bool(state.get("listing_discovery_complete")) and not pending
        save_state(self.settings.data_dir / "state.json", state)
        return {
            "mode": "merge-shards",
            "copied_titles": copied,
            "titles": len(titles),
            "pending_index": len(pending),
            "failed_ids": len(failed),
            "stats": exported["stats"],
            "fingerprint": exported["fingerprint"],
            "seed_source": seed_source,
            "resolved_seeds": resolved_seeds,
            "failed_seeds": failed_seeds,
            "seed_ids": seed_ids,
        }
