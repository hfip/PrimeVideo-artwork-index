from __future__ import annotations

import argparse
import json
import os
import sys

from primevideo_index.config import load_settings
from primevideo_index.pipeline import Indexer, PipelineError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Index public Prime Video metadata and official artwork URLs."
    )
    parser.add_argument(
        "--mode",
        choices=(
            "smoke",
            "backfill",
            "daily",
            "auto",
            "export",
            "validate",
            "import-seeds",
            "shard",
            "merge-shards",
            "restore-titles",
            "verify-release",
            "arabic-shard",
            "merge-arabic",
            "build-pages",
        ),
        default="backfill",
        help="Run mode",
    )
    parser.add_argument("--max-titles", type=int, default=None, help="Maximum titles to index in this run")
    parser.add_argument(
        "--with-episodes",
        dest="with_episodes",
        action="store_true",
        default=True,
        help="Fetch seasons and episodes (default)",
    )
    parser.add_argument(
        "--no-episodes",
        dest="with_episodes",
        action="store_false",
        help="Skip episode fetch for a faster run",
    )
    parser.add_argument("--json", action="store_true", help="Print the run summary as JSON")
    parser.add_argument("--pause", type=float, default=None, help="Polite delay between HTTP requests in seconds")
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Parallel workers (default 3)",
    )
    parser.add_argument(
        "--time-budget-minutes",
        type=float,
        default=None,
        help="Stop resolve/index loops after N minutes; 0 means no limit",
    )
    parser.add_argument("--shard-index", type=int, default=0, help="Zero-based shard index")
    parser.add_argument("--shard-count", type=int, default=1, help="Total shard count")
    parser.add_argument("--shard-output", default=None, help="Directory for shard title files and the shard report")
    parser.add_argument("--shard-input", default=None, help="Directory containing downloaded shard outputs")
    parser.add_argument("--seed-url", default=None, help="Public id-list URL used only to extract Prime Video ids")
    parser.add_argument("--recheck-arabic", action="store_true", help="Recheck titles that already have an Arabic lookup timestamp")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.mode == "validate":
        from primevideo_index.validate import main as validate_main

        validate_argv = ["--json"] if args.json else []
        return validate_main(validate_argv)

    settings = load_settings(
        mode=args.mode,
        max_titles=args.max_titles,
        with_episodes=args.with_episodes,
        pause=args.pause,
        workers=args.workers,
        time_budget_minutes=args.time_budget_minutes,
        recheck_arabic=args.recheck_arabic,
    )
    indexer = Indexer(settings)
    indexer.shard_index = args.shard_index
    indexer.shard_count = args.shard_count
    indexer.shard_output = args.shard_output
    indexer.shard_input = args.shard_input
    indexer.seed_url = args.seed_url
    try:
        result = indexer.run()
    except PipelineError as exc:
        print(f"Smoke or pipeline check failed: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"Unexpected error: {exc}", file=sys.stderr)
        return 1

    write_step_summary(result)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.mode == "smoke":
        print("Prime Video smoke check succeeded.")
        print(f"Observed region: {result.get('observed_region')}")
        print(f"Rating country: {result.get('rating_country')}")
        print(f"HTML language: {result.get('html_lang')}")
        print(f"Sample title: {result.get('smoke_title')} ({result.get('smoke_title_id')})")
        return 0

    print(f"Mode: {result.get('mode')}")
    print(f"Titles indexed now: {result.get('indexed_titles', 0)}")
    print(f"Total titles in the index: {result.get('titles', 0)}")
    if "episodes_before" in result:
        print(f"Episodes before run: {result.get('episodes_before')}")
        print(f"Episodes after run: {result.get('episodes_after')}")
        print(f"Ids marked unavailable: {result.get('marked_unavailable', 0)}")
        print(f"Elapsed seconds: {result.get('elapsed_seconds', 0)}")
    if result.get("time_budget_hit"):
        print("Indexing stopped after the time budget; crawl state was saved for the next run.")
    if "pending_index" in result:
        print(f"Titles waiting for details: {result.get('pending_index')}")
        print(f"Discovery complete: {'yes' if result.get('discovery_complete') else 'no'}")
    print(f"Content changed: {'yes' if result.get('changed') else 'no'}")
    return 0


def write_step_summary(result: dict) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [
        "## Prime Video index run",
        "",
        f"- Mode: `{result.get('mode')}`",
        f"- Titles indexed: {result.get('indexed_titles', 0)}",
        f"- Episodes before: {result.get('episodes_before', 'n/a')}",
        f"- Episodes after: {result.get('episodes_after', 'n/a')}",
        f"- Ids marked unavailable: {result.get('marked_unavailable', 0)}",
        f"- Time used: {result.get('elapsed_seconds', 0)} seconds",
        f"- Time budget reached: {'yes' if result.get('time_budget_hit') else 'no'}",
        f"- Pending index: {result.get('pending_index', 'n/a')}",
        f"- Observed region: {result.get('observed_region', 'n/a')}",
        "",
    ]
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
