from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from primevideo_index.config import repo_root
from primevideo_index.merge_records import newest_wins
from primevideo_index.pipeline import load_existing_titles
from primevideo_index.state import empty_state, load_state, save_state


GENERATED_PATHS = ("data", "docs/data", "docs/feed.xml", "llms.txt", "docs/llms.txt")
RECENT_LIMIT = 250


def _text(value: Any) -> str:
    return str(value or "")


def _later(left: Any, right: Any) -> Any:
    if not left:
        return right
    if not right:
        return left
    return right if _text(right) >= _text(left) else left


def _earlier(left: Any, right: Any) -> Any:
    if not left:
        return right
    if not right:
        return left
    return right if _text(right) < _text(left) else left


def _ordered_union(*groups: Any) -> list[str]:
    return list(dict.fromkeys(str(item) for group in groups for item in (group or []) if item))


def _sorted_union(*groups: Any) -> list[str]:
    return sorted({str(item) for group in groups for item in (group or []) if item})


def _merge_timestamp_map(main_map: Any, run_map: Any, *, earliest: bool = False) -> dict[str, str]:
    merged = {str(key): str(value) for key, value in (main_map or {}).items() if value}
    chooser = _earlier if earliest else _later
    for key, value in (run_map or {}).items():
        if not value:
            continue
        stamp = str(value)
        current = merged.get(str(key))
        merged[str(key)] = stamp if not current else str(chooser(current, stamp))
    return merged


def _recent_key(item: Any) -> tuple[str, str, str, str, str] | None:
    if not isinstance(item, dict):
        return None
    return (
        str(item.get("id") or ""),
        str(item.get("kind") or ""),
        str(item.get("detected_at") or ""),
        str(item.get("season_id") or ""),
        str(item.get("episode_id") or ""),
    )


def _merge_recent(main_recent: Any, run_recent: Any) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for item in list(run_recent or []) + list(main_recent or []):
        key = _recent_key(item)
        if key is None or key in seen:
            continue
        seen.add(key)
        merged.append(item)
    merged.sort(key=lambda item: str(item.get("detected_at") or ""), reverse=True)
    return merged[:RECENT_LIMIT]


def _merge_dict_prefer_run(main_map: Any, run_map: Any) -> dict[str, Any]:
    merged = {str(key): value for key, value in (main_map or {}).items()}
    for key, value in (run_map or {}).items():
        merged[str(key)] = value
    return merged


def _merge_listing_artwork(main_map: Any, run_map: Any) -> dict[str, dict[str, Any]]:
    merged = {
        str(key): dict(value)
        for key, value in (main_map or {}).items()
        if isinstance(value, dict)
    }
    for key, value in (run_map or {}).items():
        if not isinstance(value, dict):
            continue
        current = dict(merged.get(str(key)) or {})
        for field, field_value in value.items():
            if field_value not in (None, "", {}, []):
                current[field] = field_value
            elif field not in current:
                current[field] = field_value
        merged[str(key)] = current
    return merged


def _merge_rounds(main_rounds: Any, run_rounds: Any) -> list[Any]:
    merged: list[Any] = []
    seen: set[str] = set()
    for item in list(main_rounds or []) + list(run_rounds or []):
        marker = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, dict) else str(item)
        if marker in seen:
            continue
        seen.add(marker)
        merged.append(item)
    return merged[-40:]


def _prefer_run_listing_progress(main_state: dict[str, Any], run_state: dict[str, Any]) -> bool:
    run_visited = len(run_state.get("visited_listing_urls") or [])
    main_visited = len(main_state.get("visited_listing_urls") or [])
    if run_visited != main_visited:
        return run_visited > main_visited
    return bool(run_state.get("updated_at")) and _text(run_state.get("updated_at")) >= _text(main_state.get("updated_at"))


def merge_state(main_state: dict[str, Any], run_state: dict[str, Any]) -> dict[str, Any]:
    main_state = main_state or {}
    run_state = run_state or {}
    merged = empty_state()
    for source in (main_state, run_state):
        for key, value in source.items():
            if str(key).startswith("_"):
                continue
            if key not in merged:
                merged[key] = value

    resolved = {str(key): str(value) if value else "" for key, value in (main_state.get("resolved_ids") or {}).items()}
    resolved.update({str(key): str(value) for key, value in (run_state.get("resolved_ids") or {}).items() if value})
    merged["resolved_ids"] = resolved
    merged["pending_index_ids"] = _ordered_union(
        run_state.get("pending_index_ids"),
        main_state.get("pending_index_ids"),
    )
    merged["listing_ids"] = _sorted_union(main_state.get("listing_ids"), run_state.get("listing_ids"))
    merged["first_seen"] = _merge_timestamp_map(
        main_state.get("first_seen"),
        run_state.get("first_seen"),
        earliest=True,
    )
    merged["recent"] = _merge_recent(main_state.get("recent"), run_state.get("recent"))
    merged["gap_attempts"] = _merge_timestamp_map(main_state.get("gap_attempts"), run_state.get("gap_attempts"))
    merged["unavailable_attempts"] = _merge_timestamp_map(
        main_state.get("unavailable_attempts"),
        run_state.get("unavailable_attempts"),
    )
    merged["unavailable_ids"] = _sorted_union(main_state.get("unavailable_ids"), run_state.get("unavailable_ids"))
    reasons = {str(key): str(value) for key, value in (main_state.get("unavailable_reasons") or {}).items() if value}
    reasons.update(
        {str(key): str(value) for key, value in (run_state.get("unavailable_reasons") or {}).items() if value}
    )
    merged["unavailable_reasons"] = reasons
    merged["titles"] = _merge_dict_prefer_run(main_state.get("titles"), run_state.get("titles"))
    merged["listing_artwork"] = _merge_listing_artwork(
        main_state.get("listing_artwork"),
        run_state.get("listing_artwork"),
    )
    merged["visited_listing_urls"] = _sorted_union(
        main_state.get("visited_listing_urls"),
        run_state.get("visited_listing_urls"),
    )
    merged["seed_ids"] = _ordered_union(main_state.get("seed_ids"), run_state.get("seed_ids"))
    seed_source = dict(main_state.get("seed_source") or {})
    seed_source.update(dict(run_state.get("seed_source") or {}))
    merged["seed_source"] = seed_source
    main_results = dict(main_state.get("seed_results") or {})
    run_results = dict(run_state.get("seed_results") or {})
    if _text(run_results.get("updated_at")) >= _text(main_results.get("updated_at")) and run_results:
        merged["seed_results"] = run_results
    else:
        merged["seed_results"] = main_results or run_results
    merged["bfs_rounds"] = _merge_rounds(main_state.get("bfs_rounds"), run_state.get("bfs_rounds"))
    if run_state.get("last_round_new_ids") is not None:
        merged["last_round_new_ids"] = run_state.get("last_round_new_ids")
    else:
        merged["last_round_new_ids"] = main_state.get("last_round_new_ids")

    listing_source = run_state if _prefer_run_listing_progress(main_state, run_state) else main_state
    merged["listing_pages_since_new"] = int(listing_source.get("listing_pages_since_new") or 0)
    merged["listing_saturated"] = bool(listing_source.get("listing_saturated"))
    merged["pending_listing_urls"] = _ordered_union(
        run_state.get("pending_listing_urls"),
        main_state.get("pending_listing_urls"),
    )
    listing_complete = bool(
        main_state.get("listing_discovery_complete") or run_state.get("listing_discovery_complete")
    ) and not merged["pending_listing_urls"]
    merged["listing_discovery_complete"] = listing_complete

    for key in ("observed_region", "observed_rating_country"):
        merged[key] = run_state.get(key) or main_state.get(key)
    merged["updated_at"] = _later(main_state.get("updated_at"), run_state.get("updated_at"))
    merged["fingerprint"] = run_state.get("fingerprint") or main_state.get("fingerprint")
    merged["version"] = max(int(main_state.get("version") or 1), int(run_state.get("version") or 1))
    merged["discovery_complete"] = listing_complete and not (
        merged["pending_index_ids"] or merged["pending_listing_urls"]
    )
    return merged


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, check=False, text=True, capture_output=True)


def reinstall_editable(root: Path) -> None:
    # --no-build-isolation cannot import setuptools.build_meta unless setuptools
    # is already installed in the runner environment.
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "setuptools>=68", "wheel"],
        cwd=root,
    )
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--no-build-isolation", "-e", "."],
        cwd=root,
    )


def publish(message: str, root: Path | None = None) -> int:
    root = root or repo_root()
    snapshot = Path("/tmp/primevideo-publish-snapshot")
    if snapshot.exists():
        shutil.rmtree(snapshot)
    snapshot.mkdir(parents=True)
    titles_dir = root / "data" / "titles"
    if titles_dir.exists():
        shutil.copytree(titles_dir, snapshot / "titles")
    state_path = root / "data" / "state.json"
    if state_path.exists():
        shutil.copy2(state_path, snapshot / "state.json")

    subprocess.check_call(["git", "config", "user.name", "github-actions[bot]"], cwd=root)
    subprocess.check_call(
        ["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"],
        cwd=root,
    )

    for attempt in range(1, 6):
        subprocess.check_call(["git", "fetch", "origin", "main"], cwd=root)
        if attempt > 1 or run(["git", "merge-base", "--is-ancestor", "origin/main", "HEAD"], root).returncode != 0:
            # Generated files must not be rebased. Rebuild them on current main.
            run_titles = load_existing_titles(snapshot)
            run_state = load_state(snapshot / "state.json") if (snapshot / "state.json").exists() else {}
            subprocess.check_call(["git", "reset", "--hard", "origin/main"], cwd=root)
            reinstall_editable(root)
            subprocess.check_call(
                [sys.executable, "-m", "primevideo_index", "--mode", "restore-titles"],
                cwd=root,
            )
            from primevideo_index.bulk_store import ensure_working_dataset
            from primevideo_index.release_store import RestoreError

            try:
                ensure_working_dataset(root / "data")
            except RestoreError as exc:
                print(f"Restore after conflict failed: {exc}")
                return 1
            main_titles = load_existing_titles(root / "data")
            merged_titles = newest_wins(main_titles, run_titles)
            titles_out = root / "data" / "titles"
            titles_out.mkdir(parents=True, exist_ok=True)
            for title_id, record in merged_titles.items():
                (titles_out / f"{title_id}.json").write_text(
                    json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n",
                    encoding="utf-8",
                )
            main_state = load_state(root / "data" / "state.json")
            save_state(root / "data" / "state.json", merge_state(main_state, run_state))
            subprocess.check_call([sys.executable, "-m", "primevideo_index", "--mode", "export"], cwd=root)

        from primevideo_index.bulk_store import prepare_git_dataset
        from primevideo_index.release_store import RestoreError

        try:
            prepare_git_dataset(root / "data")
        except RestoreError as exc:
            print(f"Refusing to commit incomplete crawl state: {exc}")
            return 1
        subprocess.check_call(
            ["git", "rm", "--cached", "--ignore-unmatch", "data/catalog.json"],
            cwd=root,
        )
        subprocess.check_call(["git", "add", *GENERATED_PATHS], cwd=root)
        if run(["git", "diff", "--cached", "--quiet"], root).returncode == 0:
            print("No file changes.")
            return 0
        subprocess.check_call(["git", "commit", "-m", message], cwd=root)
        pushed = run(["git", "push", "origin", "HEAD:main"], root)
        if pushed.returncode == 0:
            return 0
        print(f"Push attempt {attempt} failed; resetting to origin/main and re-exporting.")
        print(pushed.stderr)
        time.sleep(attempt * 5)
    print("Unable to publish catalog after retries.")
    return 1


def main(argv: list[str] | None = None) -> int:
    message = "Update Prime Video artwork index"
    if argv:
        message = argv[0]
    return publish(message)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
