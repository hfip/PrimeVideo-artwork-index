from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "docs" / "app.js"


def test_dashboard_loads_first_catalog_shard_then_parallel_batches():
    source = APP.read_text(encoding="utf-8")
    assert 'async function loadJson(path, cache = "no-cache")' in source
    assert 'loadJson("data/catalog/index.json")' in source
    assert 'loadJson("data/stats.json")' in source
    assert 'loadJson("data/recent.json")' in source
    assert 'loadJson(catalogUrl(`data/catalog/${shards[0].file}`, version), "default")' in source
    assert "Promise.all" in source
    assert "CATALOG_BATCH_SIZE" in source
    assert 'cache = "default"' not in source.split("async function loadJson", 1)[1].split("function formatDate", 1)[0]
