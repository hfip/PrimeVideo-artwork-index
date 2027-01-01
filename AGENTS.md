# Agent guide

This file tells AI coding agents, LLM tools, and developers working with assistants how to read, match, and modify this repository without corrupting generated data or misusing the dataset.

Human-oriented setup lives in [`README.md`](README.md). Compact schema notes for apps live in [`llms.txt`](llms.txt). Prefer this file when you need exact keys, tables, invariants, and edit rules.

## Purpose and scope

This repository is an open Arabic and English Prime Video **metadata and artwork URL index**. It publishes:

- Bilingual titles, descriptions, genres, people, ratings, and years
- Poster, logo, and backdrop **reference URLs**
- Seasons and episodes for series
- JSON snapshots plus a gzipped SQLite database

It is **not**:

- A video or audio host
- A playback, DRM, or streaming client
- A mirror of image binaries
- An official product of any streaming platform

The indexer stores publicly accessible metadata and reference URLs only. It does not host, mirror, distribute, or provide access to video streams, audio files, DRM content, or image files.

`primevideo_url` and episode `url` values are public catalog page URLs. They are not media streams. Do not scrape, reconstruct, or request playback endpoints, `/api` routes, or `/search`.

## Repository map

| Path | Role |
| --- | --- |
| `data/` | Canonical generated dataset. Treat as indexer output. |
| `data/catalog.json` | Lightweight title index for search, browse, and matching. Compact JSON. Published as `data-latest` asset `catalog.json.gz`. Not committed. |
| `data/catalog/` | Sharded catalog index rebuilt locally. The dashboard uses generated `docs/data/browse/` pages. |
| `data/recent.json` | Rolling list of recently detected titles, seasons, episodes, and removals. Pretty-printed JSON. Cap: 250 items. |
| `data/stats.json` | Counts, artwork coverage, observed region, and last update time. Pretty-printed JSON. |
| `data/state.json` | Compact crawl queue, listing ids, first-seen dates, unavailable ids, and content fingerprint. Compact JSON. Indexer-internal. Bulky `resolved_ids`, `titles`, and `listing_artwork` maps live in `data-latest` asset `state-bulk.json.gz`. |
| `data/titles/<id>.json` | Local working copy of full title records. Restored at the start of each indexer run and gitignored after the first successful release-shard publish. |
| `data/primevideo.sqlite.gz` | Gzipped SQLite database after `VACUUM`. Generated locally and published as a GitHub Release asset. Gitignored; do not commit. |
| `data-latest` `titles-<prefix>.json.gz` | Full title records sharded by the first two id characters. Canonical store for seasons, episodes, descriptions, and people. |
| `data-latest` `manifest.json` | Release shard and bulky-asset names, counts, byte sizes, and SHA-256 checksums. |
| `data-latest` `catalog.json.gz` | Full compact catalog restored before each indexer run. |
| `data-latest` `state-bulk.json.gz` | Bulky crawl maps restored before each indexer run. A failed restore leaves the committed state file unchanged. |
| `docs/` | Static GitHub Pages dashboard (`index.html`, `app.js`, `styles.css`). |
| `docs/feed.xml` | Generated Atom feed of new titles and episodes. |
| `docs/data/` | Pages mirror of paged browse files, `recent.json`, `stats.json`, and slim `titles/<id>.json` details. |
| `schema/` | JSON Schema (draft 2020-12) for catalog, stats, recent, title records, and the release manifest. |
| `docs/schema/` | Pages mirror of `schema/`. |
| `src/primevideo_index/` | Indexer source. Change behavior here. |
| `tests/` | Pytest suite and HTML fixtures. |
| `.github/workflows/ci.yml` | Runs `pytest` and `--mode validate` on pushes and pull requests. |
| `.github/workflows/update-index.yml` | Daily indexer at `30 21 * * *` UTC. |
| `.github/workflows/watchdog.yml` | Every 6 hours, alerts on `index-health` if `update-index.yml` has no successful run in 48 hours. |
| `.github/workflows/auto-merge.yml` | Squash-merges eligible pull requests after CI succeeds. |
| `llms.txt` | Generated schema and usage notes. |
| `AGENTS.md` | This guide. Not generated. |
| `README.md` | Human setup, Pages, and local commands. |

Public URLs:

- Repository: `https://github.com/hfip/PrimeVideo-artwork-index`
- Dashboard: `https://hfip.github.io/PrimeVideo-artwork-index/`
- SQLite release asset: `https://github.com/hfip/PrimeVideo-artwork-index/releases/download/data-latest/primevideo.sqlite.gz`
- Full title shards: `https://github.com/hfip/PrimeVideo-artwork-index/releases/download/data-latest/manifest.json`

## How to consume the dataset

| Need | Read |
| --- | --- |
| Detect whether the catalog changed | `data/stats.json` |
| Daily or recent deltas | `data/recent.json` |
| Search, browse, filter | `data/catalog/index.json` shards, `data-latest` asset `catalog.json.gz`, or dashboard `docs/data/browse/` pages |
| Dashboard details | `docs/data/titles/<id>.json` |
| Seasons, episodes, descriptions, people, or full artwork | `data-latest` shard `titles-<prefix>.json.gz` for the first two id characters |
| Bulk SQL analytics | Download the `data-latest` SQLite asset |
| Validate a downloaded snapshot | `schema/*.schema.json` |

Do not load every full title record to answer a catalog search. Start with the committed `data/catalog/` shards or the `catalog.json.gz` release asset. Each Actions run restores the previous full records from the release shards, then restores `catalog.json` and the bulky crawl maps. The first run after those files left git can rebuild the catalog from restored titles or committed shards, and can rebuild resolved ids from the restored title records. If restore would drop more than 5% of titles, or if crawl state cannot be restored, the run stops and does not publish. A failed restore never replaces `data/state.json` with an empty file.

Title ids are compact Prime Video strings, not integers. Match in this order:

1. Compact `id`
2. `gti`
3. Normalized title plus `year`

`title_ar` can fall back to `title_en`. Search both.

A series detail URL is a season page. The indexer groups seasons with the season selector and `parentTitle`. `episodes_partial` is true when the season page declared more episodes than the HTML included.

Artwork URLs are official Amazon CDN references. Use stored `poster`, `logo_png`, and `backdrop` values directly. Do not download image binaries into this repository.

Exact `type` values: `MOVIE`, `SERIES`, `PROGRAM`.

## Indexer CLI

Requires Python 3.12 or newer. Crawl and export use the standard library only. `--mode validate` needs `jsonschema`. `pytest` is a development extra.

```bash
python -m pip install -e ".[dev]"
python -m primevideo_index --mode smoke
python -m primevideo_index --mode backfill --max-titles 40 --with-episodes
python -m primevideo_index --mode daily
python -m primevideo_index --mode export
python -m primevideo_index --mode validate
```

Default politeness: `0.28` seconds between request starts, 4 workers, retries on HTTP 429 and 5xx. Listing-discovered ids are indexed before related-title BFS ids. Do not lower `--pause` below `0.25` or raise `--workers` above 4 in CI without a clear reason.

Environment:

- `PRIMEVIDEO_INDEX_ROOT`: optional repo root override.

## Rules for agents modifying this repository

1. **Do not hand-edit generated files** under `data/`, `docs/data/`, `docs/feed.xml`, `llms.txt`, or `docs/llms.txt`. Change `src/primevideo_index/` and regenerate with `--mode export` or a crawl mode.
2. **Keep crawl and export stdlib-only** on Python 3.12. `jsonschema` is allowed only for `--mode validate`.
3. **Keep crawl traffic gentle.** Preserve retries, the default pause, and bounded `--max-titles` batches.
4. **Respect robots.txt.** Do not add `/api`, `/search`, playback, or DRM requests.
5. **Do not commit** SQLite files, `.env`, or image binaries.
6. **Keep documentation in neutral English** with the non-affiliation and metadata-only disclaimers.
7. After code changes, run:

```bash
pytest -q
python -m primevideo_index --mode validate
python -m primevideo_index --mode smoke
```

When you change JSON or SQLite shape, update `store.py`, `schema/`, `docs/schema/`, this file, `README.md`, and `render_llms_txt()` together, then regenerate `llms.txt`.

## Disclaimer

This project is an independent, unofficial open-source metadata indexing tool and is not affiliated with, endorsed by, or sponsored by any streaming platform or media network.

It stores publicly accessible metadata and reference URLs only. It does not host, mirror, distribute, or provide access to any video streams, audio files, DRM content, or image binaries.

All titles, descriptions, trademarks, and artwork remain the exclusive property of their respective copyright and trademark owners.

Code is released under the MIT license. Any takedown or removal requests will be honored promptly.
