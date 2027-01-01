# Prime Video Arabic & English Metadata Index

An automated, open metadata and artwork URL index for Amazon Prime Video movies, series, and programs. The repository publishes structured JSON and SQLite datasets for media apps, catalog tools, and research.

The indexer:

- Discovers the public catalog from storefront, movie, TV, category, genre, and collection HTML pages
- Collects bilingual title details from public detail pages
- Stores official poster, logo, and backdrop URLs without downloading image files
- Honors `robots.txt` and does not call `/api` or `/search`
- Can add discovery seeds from a public id list. Only the ids are imported; titles, posters, and other fields from that list are ignored, and the crawler fetches metadata and official artwork from Prime Video

The dashboard is a static Arabic page published from `docs/`.

## Region and catalog observed by the crawler

Prime Video selects catalog and ratings from the request IP. This project prefers Arabic pages (`/-/ar/`, `language=ar_AE`) and records the storefront `homeRegion` plus the rating country from detail pages.

Live checks from a United States cloud runner on 2026-12-29 found:

- `/region/eu/...` redirected to `/region/na/...`
- `/region/sa/...` and `/region/me/...` returned HTTP 200, but the hydration payload still reported `homeRegion: NA` and US ratings
- Arabic localization still worked: listing and detail pages returned `lang="ar-ae"` and `dir="rtl"`

GitHub Actions also runs from US infrastructure, so the published catalog is expected to be the US storefront with Arabic and English metadata, not the Saudi catalog. A Saudi or MENA IP may see a different title set. The indexer stores whatever public catalog the runner receives and writes the observed region into `data/stats.json`.

## Outputs

| File | Contents |
| --- | --- |
| `data/catalog.json` | Full compact title index for search and filters. Published as the `data-latest` asset `catalog.json.gz` and rebuilt locally. Not committed. |
| `data/catalog/index.json` and `data/catalog/<shard>.json` | Sharded catalog index rebuilt locally. The dashboard uses generated browse pages |
| `docs/data/titles/<id>.json` | Compact title details for the dashboard: descriptions, people, and episode summaries |
| `docs/data/browse/` | Paged dashboard listing, filter id lists, and prefix search shards. Generated during Pages deploy and not committed |
| `data/recent.json` | Recently added titles, seasons, episodes, and removals |
| `data/stats.json` | Counts by type, episode totals, artwork coverage, observed region, and last update time |
| `data/state.json` | Compact crawl queue, first-seen dates, and content fingerprint. Bulky resolved-id, title, and listing-artwork maps are published as `state-bulk.json.gz`. |
| `data/primevideo.sqlite.gz` | Gzipped relational database after `VACUUM`, generated locally and published as a release asset. Not committed. Tables: `titles`, `seasons`, `episodes`, `artwork`, `genres`, `people` |
| `data-latest` release `titles-<prefix>.json.gz` | Full title records sharded by the first two id characters, with SHA-256 checksums in `manifest.json` |
| `data-latest` release `catalog.json.gz` and `state-bulk.json.gz` | Full catalog and bulky crawl maps restored and checksum-verified before each indexer run |
| `data/titles/<id>.json` | Local working copy restored from the release shards at the start of each indexer run. Not committed after the first successful shard publish |
| `docs/feed.xml` | Atom feed of new titles and episodes |
| `docs/` | Static dashboard published on GitHub Pages |
| `llms.txt` | Schema notes and usage guidance for apps and language models |
| `schema/` | JSON Schema files for the published catalog, stats, recent updates, and title records |
| `AGENTS.md` | Guide for AI coding agents, LLM tools, and developers working with assistants |

The dashboard reads paged browse files, stats, recent updates, and slim per-title JSON from `docs/data/`. `docs/data/browse/` and `docs/data/titles/` are generated and not committed. Each listing or search page holds 50 titles. The `Deploy dashboard` workflow restores `data-latest`, rebuilds those folders, and publishes `docs/` with GitHub Pages Actions. Update, seed-backfill, and Arabic enrichment runs dispatch that deploy after they publish `data-latest`. Full records live on the rolling [`data-latest` release](https://github.com/hfip/PrimeVideo-artwork-index/releases/tag/data-latest): `manifest.json`, `titles-<prefix>.json.gz`, and [`primevideo.sqlite.gz`](https://github.com/hfip/PrimeVideo-artwork-index/releases/download/data-latest/primevideo.sqlite.gz). Each indexer run restores the previous full records from those shards before crawling. If the release is missing or corrupt, the run falls back to local `data/titles` while that directory is still present, and it refuses to publish a catalog that dropped more than 5% of titles.

## SQLite schema

```bash
curl -L -o primevideo.sqlite.gz https://github.com/hfip/PrimeVideo-artwork-index/releases/download/data-latest/primevideo.sqlite.gz
gunzip -k primevideo.sqlite.gz
```

```sql
SELECT title_ar, title_en, year, type, primevideo_url
FROM titles
WHERE type = 'SERIES' AND available = 1
ORDER BY year DESC;
```

## Local usage

Requires Python 3.12 or newer.

```bash
python -m pip install -e ".[dev]"
python -m primevideo_index --mode smoke
python -m primevideo_index --mode backfill --max-titles 40 --with-episodes
python -m primevideo_index --mode backfill --max-titles 0 --workers 3 --with-episodes
python -m http.server 8080 --directory docs
```

Then open `http://localhost:8080`.

Modes:

- `smoke`: checks `robots.txt`, an Arabic storefront page, and one public detail page, then reports the observed region
- `backfill`: walks the public listing frontier, including pagination, see-more browse grids, genres, collections, kids, and related detail-page titles, then indexes pending titles. `--max-titles 0` continues until the frontier is exhausted or the time budget is reached. Progress is stored in `data/state.json` so the next run can resume
- `daily`: after the full backfill is complete, detects newly listed titles, refreshes artwork or episode gaps at most once every 7 days per title, and marks titles that disappeared from listing pages unavailable without deleting history
- `auto`: continues `backfill` until discovery and indexing are complete, then switches to `daily`
- `import-seeds`: fetches a public id list, keeps only Prime Video ids, and prepends unseen ids to the frontier in `data/state.json`
- `shard` / `merge-shards`: index one slice of the pending frontier and combine shard outputs
- `export`: regenerates JSON, SQLite, release shards, `llms.txt`, and `docs/feed.xml` from the current records
- `restore-titles`: restores full title records from local files or the `data-latest` release shards
- `verify-release`: checks that the published release shards match the local export checksums
- `validate`: checks exported JSON against `schema/` and confirms catalog, title-file, and stats counts agree

Additional options: `--max-titles`, `--with-episodes`, `--no-episodes`, `--workers`, and `--time-budget-minutes`.

## Enable GitHub Pages

1. In the repository, open **Settings → Pages**
2. Source: **Deploy from a branch**
3. Branch: `main` and folder `/docs`
4. Save and wait for the dashboard URL to appear

The dashboard is static and does not need a build step on visit.

Published JSON Schema URLs:

- [catalog.schema.json](https://hfip.github.io/PrimeVideo-artwork-index/schema/catalog.schema.json)
- [stats.schema.json](https://hfip.github.io/PrimeVideo-artwork-index/schema/stats.schema.json)
- [recent.schema.json](https://hfip.github.io/PrimeVideo-artwork-index/schema/recent.schema.json)
- [title.schema.json](https://hfip.github.io/PrimeVideo-artwork-index/schema/title.schema.json)
- [release-manifest.schema.json](https://hfip.github.io/PrimeVideo-artwork-index/schema/release-manifest.schema.json)

## GitHub Actions

- `seed-backfill.yml`: manual workflow that can import public discovery seeds, split the pending frontier across parallel shards, merge the shard outputs, validate, and commit to `main`. Shards upload progress in chunks, merge still runs if some shards fail, and `salvage_run_id` can merge artifacts from an earlier run. Rerun it to continue leftovers. Fetch failures stay retryable.
- `update-index.yml`: runs at `00:30 Asia/Riyadh` (`21:30 UTC`) and, while the backfill is incomplete, also at `01:30`, `05:30`, `09:30`, `13:30`, and `17:30 UTC`. Each run restores previous full title records, resumes `data/state.json`, uses a 75-minute budget, commits progress, and queues the next run if the frontier is still open. After `discovery_complete: true`, extra slots exit and the `21:30 UTC` run switches to daily incremental updates. Manual runs accept `mode` and `max_titles`. Scheduled runs use `auto`. Listing-discovered titles are indexed before related-title BFS ids, already resolved aliases are not refetched, and a page fetched twice in one run is reused. It starts with a smoke check so blocking is visible. The job uses a 75-minute indexer budget, a 120-minute timeout, and a non-overlapping concurrency group. After export it runs `--mode validate`. If validation fails, the job writes the first errors to the step summary, skips the data commit and the release upload, and opens or comments on an `index-health` issue. After a successful validation it checks catalog health. If total titles fell by more than 5%, or the run saved 0 titles after a catalog already existed, publishing is skipped. After successful validation and health checks it uploads `primevideo.sqlite.gz`, `manifest.json`, and `titles-*.json.gz` to the rolling `data-latest` GitHub Release, verifies the published checksums, then commits `data/`, `docs/data/`, `docs/feed.xml`, `llms.txt`, and `docs/llms.txt` through the conflict-safe publish path. The first successful run after this layout change also stops tracking `data/titles` in git. The next healthy run comments on an open health issue and closes it.
- `watchdog.yml`: every 6 hours (`17 */6 * * *`) and on manual dispatch, checks the last successful `update-index.yml` run through the GitHub API. If that successful run is more than 48 hours old, or none exists, the watchdog opens or comments on the existing `index-health` issue.
- `ci.yml`: runs `pytest` and `--mode validate` against the committed data on pushes and pull requests.
- `auto-merge.yml`: after `ci.yml` succeeds on a pull request, squash-merges eligible PRs into `main` when the author is the repository owner or a bot.

Repository settings the owner must confirm:

1. **Settings → Pages**: Source **GitHub Actions**
2. **Settings → Actions → General → Workflow permissions**: Read and write permissions, so the daily job can commit data, upload the release asset, and manage the health issue
3. **Settings → Actions → General**: Allow GitHub Actions to create and approve pull requests is optional for this setup; auto-merge uses `gh pr merge` with the workflow token
4. **Settings → General → Pull Requests**: squash merging should stay enabled

## Tests

```bash
pytest -q
python -m primevideo_index --mode validate
```

The tests cover hydration parsing, listing discovery, artwork URL normalization, bilingual detail merge, robots.txt enforcement, SQLite / JSON / `llms.txt` / Atom feed generation, catalog health checks, watchdog freshness checks, JSON Schema validation, and workflow publish gates.

## Limitations

- There is no public sitemap. Discovery walks public listing pages and their HTML pagination links.
- Episode rows come from the season detail HTML. When a season declares more episodes than that page includes, the title is marked `episodes_partial`.
- `/api` and `/search` are disallowed by robots.txt and are not requested.
- Arabic localization is partial. English text and artwork are kept as fallback, and language-specific artwork URLs are stored when they differ.
- A series URL is a season page. Seasons are grouped with the season selector and `parentTitle`.
- Image files are not downloaded or re-hosted.

## Disclaimer & Licensing

This project is an independent, unofficial open-source metadata indexing tool and is not affiliated with, endorsed by, or sponsored by any streaming platform or media network.

It stores publicly accessible metadata and reference URLs only. It does not host, mirror, distribute, or provide access to any video streams, audio files, DRM content, or image binaries.

All titles, descriptions, trademarks, and artwork remain the exclusive property of their respective copyright and trademark owners.

Code is released under the MIT license. Any takedown or removal requests will be honored promptly.
