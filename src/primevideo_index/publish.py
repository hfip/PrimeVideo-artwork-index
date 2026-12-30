from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from primevideo_index.config import repo_root
from primevideo_index.pipeline import load_existing_titles
from primevideo_index.state import load_state, save_state


GENERATED_PATHS = ("data", "docs/data", "docs/feed.xml", "llms.txt", "docs/llms.txt")


def title_stamp(record: dict[str, Any]) -> str:
    return str(record.get("last_seen") or record.get("first_seen") or "")


def newest_wins(
    base: dict[str, dict[str, Any]],
    incoming: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    merged = dict(base)
    for title_id, record in incoming.items():
        current = merged.get(title_id)
        if current is None or title_stamp(record) >= title_stamp(current):
            merged[title_id] = record
    return merged


def merge_state(main_state: dict[str, Any], run_state: dict[str, Any]) -> dict[str, Any]:
    merged = dict(main_state)
    pending = list(
        dict.fromkeys(
            [str(x) for x in run_state.get("pending_index_ids") or []]
            + [str(x) for x in main_state.get("pending_index_ids") or []]
        )
    )
    merged["pending_index_ids"] = pending
    resolved = dict(main_state.get("resolved_ids") or {})
    resolved.update({str(k): str(v) for k, v in (run_state.get("resolved_ids") or {}).items() if v})
    merged["resolved_ids"] = resolved
    for key in ("seed_source", "seed_ids", "seed_results", "listing_discovery_complete", "discovery_complete"):
        if run_state.get(key) and not merged.get(key):
            merged[key] = run_state[key]
    return merged


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, check=False, text=True, capture_output=True)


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
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-e", "."], cwd=root)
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

        subprocess.check_call(["git", "add", *GENERATED_PATHS], cwd=root)
        if run(["git", "diff", "--cached", "--quiet"], root).returncode == 0:
            print("No file changes.")
            return 0
        if attempt == 1:
            subprocess.check_call(["git", "commit", "-m", message], cwd=root)
        else:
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
