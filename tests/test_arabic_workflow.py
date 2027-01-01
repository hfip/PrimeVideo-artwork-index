from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "arabic-enrich.yml"


def test_arabic_workflow_is_sharded_resumable_and_shares_publish_lock():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "workflow_dispatch" in text
    assert "group: update-index" in text
    assert "cancel-in-progress: false" in text
    assert "--mode arabic-shard" in text
    assert "--mode merge-arabic" in text
    assert "primevideo_index.salvage_artifacts" in text
    assert "salvage_run_id" in text
    assert "shard-${{ matrix.shard }}-6" in text
    assert "catalog.json.gz" in text
    assert "state-bulk.json.gz" in text
    assert "--pause 0.4" in text
    assert "path: data/state.json" in text
    assert text.count("timeout-minutes: 150") >= 3
    assert text.count("gh workflow run deploy-pages.yml --ref main") == 2
    assert "actions: write" in text
