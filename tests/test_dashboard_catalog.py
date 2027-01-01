from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "docs" / "app.js"


def test_dashboard_loads_paged_browse_files_instead_of_heavy_shards():
    source = APP.read_text(encoding="utf-8")
    assert 'async function loadJson(path, cache = "no-cache")' in source
    assert 'loadJson("data/browse/index.json")' in source
    assert 'loadJson("data/stats.json")' in source
    assert 'loadJson("data/recent.json")' in source
    assert "data/browse/pages/" in source
    assert "data/browse/filters/" in source
    assert "data/browse/search/" in source
    assert "data/browse/cards/" in source
    assert "data/catalog/" not in source
    assert "PAGE_SIZE = 50" in source
    assert "فيه عربي" in Path(__file__).resolve().parents[1].joinpath("docs/index.html").read_text(encoding="utf-8")
    assert 'badge("عربي"' in source
    assert 'filters/arabic' in source or 'kind === "arabic"' in source
