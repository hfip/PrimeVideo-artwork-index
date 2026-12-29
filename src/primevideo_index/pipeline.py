from __future__ import annotations

import json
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
    MAX_LISTING_PAGES,
    ROBOTS_URL,
    SMOKE_TITLE_ID,
    Settings,
)
from primevideo_index.discover import (
    genre_paths_from_categories,
    listing_region,
    listing_seed_paths,
    next_listing_url,
    parse_listing_entities,
)
from primevideo_index.http_client import HttpClient, HttpError
from primevideo_index.hydration import HydrationError, extract_hydration, html_attrs
from primevideo_index.metadata import build_title_record, parse_detail_page
from primevideo_index.robots import RobotsPolicy
from primevideo_index.state import (
    StateError,
    clear_gap_attempt,
    content_fingerprint,
    gap_retry_due,
    load_state,
    mark_first_seen,
    mark_gap_attempt,
    mark_listing_unavailable,
    push_recent,
    queue_title_refresh,
    save_state,
    utc_now,
)
from primevideo_index.store import export_outputs, write_json
from primevideo_index.textutil import listing_url, primevideo_detail_url


class PipelineError(RuntimeError):
    pass


def load_existing_titles(data_dir: Path) -> dict[str, dict[str, Any]]:
    titles: dict[str, dict[str, Any]] = {}
    titles_dir = data_dir / "titles"
    if titles_dir.exists():
        for path in titles_dir.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and payload.get("id") is not None:
                titles[str(payload["id"])] = payload
    catalog_path = data_dir / "catalog.json"
    if not titles and catalog_path.exists():
        try:
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            catalog = {}
        for item in catalog.get("titles") or []:
            if item.get("id") is not None:
                titles[str(item["id"])] = item
    return titles


def stored_episode_rows(title: dict[str, Any]) -> int:
    return sum(len(season.get("episodes") or []) for season in title.get("seasons") or [])


def title_has_gap(title: dict[str, Any]) -> bool:
    art = title.get("artwork") or {}
    if not (art.get("poster") or title.get("poster")):
        return True
    if not (art.get("logo") or title.get("logo")):
        return True
    if not str(title.get("title_ar") or "").strip():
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
        self.marked_unavailable_ids: list[str] = []
        self.observed_region: str | None = None
        self.observed_rating_country: str | None = None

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
        try:
            return self.client.get_text(url, headers={"Accept-Language": profile["accept_language"]})
        except HttpError as exc:
            raise PipelineError(f"Unable to fetch {url} ({exc.status}).") from exc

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

    def discover(self, state: dict[str, Any]) -> dict[str, Any]:
        discovered: dict[str, dict[str, Any]] = {}
        pages_fetched = 0
        seed_paths = listing_seed_paths()
        extra_genres: list[str] = []
        discovery_cap = None
        if self.settings.max_titles not in (None, 0):
            discovery_cap = max(int(self.settings.max_titles) * 4, 40)

        def crawl_path(path: str, language: str) -> None:
            nonlocal pages_fetched
            url = listing_url(path, language=language)
            seen_urls: set[str] = set()
            for _page in range(MAX_LISTING_PAGES):
                if self.budget_exceeded():
                    return
                if url in seen_urls:
                    return
                seen_urls.add(url)
                try:
                    payload, _attrs = self.fetch_payload(url, language=language)
                except PipelineError as exc:
                    print(f"Skipping listing page {url}: {exc}", flush=True)
                    return
                pages_fetched += 1
                if discovery_cap is not None and len(discovered) >= discovery_cap:
                    return
                region = listing_region(payload)
                if region:
                    self.observed_region = region
                    state["observed_region"] = region
                if path == "/categories" and language == "ar":
                    extra_genres.extend(genre_paths_from_categories(payload))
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
                nxt = next_listing_url(payload)
                if not nxt:
                    return
                url = nxt

        for path in seed_paths:
            if self.budget_exceeded():
                break
            if discovery_cap is not None and len(discovered) >= discovery_cap:
                break
            crawl_path(path, "ar")
            if self.budget_exceeded():
                break
            if discovery_cap is not None and len(discovered) >= discovery_cap:
                break
            crawl_path(path, "en")

        for path in extra_genres:
            if path in seed_paths:
                continue
            if self.budget_exceeded():
                break
            if discovery_cap is not None and len(discovered) >= discovery_cap:
                break
            crawl_path(path, "ar")

        previous = set(str(x) for x in state.get("listing_ids") or [])
        current_ids = set(discovered)
        added = sorted(current_ids - previous)
        discovery_complete = (not self.time_budget_hit) and (
            discovery_cap is None or len(discovered) < discovery_cap
        )
        # A capped sample run is not a full catalog snapshot, so do not treat
        # unseen listing ids as removals.
        removed = sorted(previous - current_ids) if previous and discovery_complete else []
        pending = [str(x) for x in state.get("pending_index_ids") or []]
        resolved = state.get("resolved_ids") or {}
        for listing_id in sorted(current_ids):
            if listing_id not in pending and not resolved.get(listing_id):
                pending.append(listing_id)
        # Keep previously pending ids that are still listed.
        pending = [pid for pid in pending if pid in current_ids or pid in previous]
        state["pending_index_ids"] = list(dict.fromkeys(pending))
        state["listing_ids"] = sorted(current_ids | previous)
        state["discovery_complete"] = discovery_complete
        state["_discovered"] = discovered
        return {
            "added": added,
            "removed": removed,
            "discovered": discovered,
            "pages_fetched": pages_fetched,
            "complete": discovery_complete,
        }

    def _fetch_detail(self, listing_id: str, language: str) -> dict[str, Any] | None:
        url = primevideo_detail_url(listing_id, language=language)
        try:
            payload, _attrs = self.fetch_payload(url, language=language)
        except PipelineError as exc:
            print(f"Unable to fetch detail {listing_id} ({language}): {exc}", flush=True)
            return None
        try:
            return parse_detail_page(payload, language=language)
        except Exception as exc:  # noqa: BLE001
            print(f"Unable to parse detail {listing_id} ({language}): {exc}", flush=True)
            return None

    def index_one(self, listing_id: str, listing: dict[str, Any] | None) -> dict[str, Any] | None:
        detail_ar = self._fetch_detail(listing_id, "ar")
        detail_en = self._fetch_detail(listing_id, "en")
        primary = detail_ar or detail_en
        if not primary:
            return None
        if primary.get("rating_country"):
            self.observed_rating_country = primary.get("rating_country")
        season_pages: list[dict[str, Any]] = []
        if primary.get("type") != "MOVIE" and self.settings.with_episodes:
            season_rows = primary.get("seasons") or []
            if not season_rows:
                season_pages.append({"ar": detail_ar or {}, "en": detail_en or {}})
            for row in season_rows:
                compact = row.get("compact_id")
                if not compact:
                    continue
                if compact == (detail_ar or {}).get("compact_id") or compact == listing_id:
                    season_pages.append({"ar": detail_ar or {}, "en": detail_en or {}})
                    continue
                season_pages.append(
                    {
                        "ar": self._fetch_detail(str(compact), "ar") or {},
                        "en": self._fetch_detail(str(compact), "en") or {},
                    }
                )
        elif primary.get("type") != "MOVIE":
            season_pages.append({"ar": detail_ar or {}, "en": detail_en or {}})
        listing = dict(listing or {})
        listing.setdefault("listing_id", listing_id)
        return build_title_record(
            listing=listing,
            detail_ar=detail_ar,
            detail_en=detail_en,
            season_pages=season_pages or None,
        )

    def index_pending(
        self,
        state: dict[str, Any],
        existing: dict[str, dict[str, Any]],
        discovered: dict[str, dict[str, Any]],
        limit: int | None,
    ) -> list[str]:
        pending = [str(x) for x in state.get("pending_index_ids") or []]
        selected: list[str] = []
        remaining: list[str] = []
        resolved = state.setdefault("resolved_ids", {})
        already_canonical = {str(v) for v in resolved.values() if v}

        for listing_id in pending:
            canonical = resolved.get(listing_id)
            if canonical and canonical in existing and listing_id not in discovered:
                remaining.append(listing_id)
                continue
            if canonical and canonical in already_canonical and canonical in existing:
                # Another season of an already indexed series.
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
            try:
                return listing_id, self.index_one(listing_id, listing), None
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
                existing[title_id] = record
                resolved[listing_id] = title_id
                for alias in record.get("listing_ids") or []:
                    resolved[str(alias)] = title_id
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

            state["pending_index_ids"] = list(dict.fromkeys(remaining + [lid for lid in selected if lid not in pending]))
            save_state(self.settings.data_dir / "state.json", state)
            print(
                f"Indexed {len(indexed_now)} titles this run; stored total {len(existing)}",
                flush=True,
            )

        leftover = remaining + [lid for lid in selected if resolved.get(lid) in (None, "")]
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

        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            state = load_state(self.settings.data_dir / "state.json")
        except StateError as exc:
            raise PipelineError(str(exc)) from exc
        existing = load_existing_titles(self.settings.data_dir)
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
        discovered_info = self.discover(state)
        discovered = discovered_info.get("discovered") or {}
        if mode == "daily":
            queue_catalog_gaps(state, existing)
            # Re-queue newly discovered listing ids.
            pending = [str(x) for x in state.get("pending_index_ids") or []]
            for listing_id in discovered_info.get("added") or []:
                if listing_id not in pending:
                    pending.append(listing_id)
            state["pending_index_ids"] = pending

        if self.settings.max_titles == 0:
            limit = None
        elif mode == "daily":
            limit = self.settings.max_titles or DEFAULT_DAILY_TITLES
        else:
            limit = self.settings.max_titles or DEFAULT_BACKFILL_TITLES

        indexed = self.index_pending(state, existing, discovered, limit=limit)
        self.mark_removed_titles(
            state,
            existing,
            discovered_info.get("removed") or [],
            set(discovered),
        )
        state.pop("_discovered", None)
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
