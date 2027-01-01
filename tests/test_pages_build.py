import json
from pathlib import Path

from primevideo_index.store import build_dashboard_data


def test_build_dashboard_data_writes_catalog_and_slim_titles(tmp_path: Path):
    data_dir = tmp_path / "data"
    docs_data = tmp_path / "docs" / "data"
    data_dir.mkdir()
    (data_dir / "stats.json").write_text(
        json.dumps({"generated_at": "2026-12-31T00:00:00Z", "total_titles": 1}),
        encoding="utf-8",
    )
    (data_dir / "recent.json").write_text(json.dumps({"items": []}), encoding="utf-8")
    title = {
        "id": "0AAA",
        "type": "MOVIE",
        "title_ar": "أبناء الرجال",
        "title_en": "Children of Men",
        "description_ar": "وصف",
        "description_en": "Desc",
        "year": 2007,
        "genres": [{"id": "g1", "title_ar": "دراما", "title_en": "Drama"}],
        "people": [],
        "available": True,
        "duration": 100,
        "season_count": 0,
        "episode_count": 0,
        "seasons": [],
        "artwork": {"poster": "https://example.test/poster.jpg"},
        "primevideo_url": "https://www.primevideo.com/detail/0AAA",
        "first_seen": "2026-12-31T00:00:00Z",
    }
    result = build_dashboard_data(data_dir=data_dir, docs_data_dir=docs_data, titles=[title])
    assert result["catalog"] == 1
    index = json.loads((docs_data / "browse" / "index.json").read_text(encoding="utf-8"))
    assert index["count"] == 1
    page = json.loads((docs_data / "browse" / "pages" / "title" / "0001.json").read_text(encoding="utf-8"))
    assert page["titles"][0]["id"] == "0AAA"
    assert page["titles"][0]["poster"] == "https://example.test/poster.jpg"
    assert page["titles"][0]["ar"] == 1
    search = json.loads((docs_data / "browse" / "search" / "index.json").read_text(encoding="utf-8"))
    assert "اب" in search["prefixes"] or "ch" in search["prefixes"]
    detail = json.loads((docs_data / "titles" / "0AAA.json").read_text(encoding="utf-8"))
    assert detail["description_ar"] == "وصف"
    assert "artwork" not in detail
    assert (docs_data / "stats.json").exists()
