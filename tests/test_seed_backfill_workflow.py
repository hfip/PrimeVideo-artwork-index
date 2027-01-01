from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "seed-backfill.yml"


def test_seed_backfill_workflow_shards_and_merges():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "workflow_dispatch" in text
    assert "mode import-seeds" in text or "--mode import-seeds" in text
    assert "--mode shard" in text
    assert "--mode merge-shards" in text
    assert "primevideo_index.publish" in text
    assert "git pull --rebase origin main" not in text
    assert "primevideo.sqlite.gz" in text
    assert "restore-titles" in text
    assert "verify-release" in text
    assert "git rm -r --cached --ignore-unmatch data/titles" in text
    assert "git rm --cached --ignore-unmatch data/catalog.json" in text
    assert "data/release/catalog.json.gz" in text
    assert "data/release/state-bulk.json.gz" in text
    assert text.index("Commit merged catalog") < text.index("Publish SQLite and title release assets")
    assert "group: update-index" in text
    assert "cancel-in-progress: false" in text
    assert "salvage_run_id" in text
    assert "!cancelled()" in text
    assert "shard-${{ matrix.shard }}-1" in text
    assert "primevideo_index.salvage_artifacts" in text
    assert text.count("timeout-minutes: 150") >= 3
    assert "actions/download-artifact@v4\n        with:\n          run-id:" not in text
    assert text.count("python -m primevideo_index.salvage_artifacts") == 2
    assert "--expected-shards" in text
    assert 'state["shard_count"] = count' in text
    assert text.count("gh workflow run deploy-pages.yml --ref main") == 2
    assert "actions: write" in text
