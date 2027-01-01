import json
import sqlite3
from pathlib import Path

from primevideo_index.state import empty_state
from primevideo_index.store import export_outputs
from primevideo_index.validate import validate_dataset


def _title():
    return {
        "id": "0M1QP2ZSCW1HZOHASFENK2P9ZM",
        "gti": "amzn1.dv.gti.746c6f90-08b9-4af4-a7b2-5472064b00d2",
        "listing_ids": ["B0HF4GRKLF"],
        "type": "MOVIE",
        "title_ar": "Verity - حقيقة",
        "title_en": "Verity",
        "description_ar": "وصف",
        "description_en": "Desc",
        "year": 2026,
        "genres": [{"id": "av_genre_drama", "title_ar": "دراما", "title_en": "Drama"}],
        "people": [{"id": None, "name_ar": "Anne Hathaway", "name_en": "Anne Hathaway", "role": "cast"}],
        "studios": ["Amazon MGM Studios"],
        "rating": "R",
        "imdb_score": 6.0,
        "available": True,
        "duration": 7020,
        "season_count": 0,
        "episode_count": 0,
        "episodes_partial": False,
        "seasons": [],
        "artwork": {
            "poster": "https://m.media-amazon.com/images/S/pv-target-images/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg",
            "logo": "https://m.media-amazon.com/images/S/pv-target-images/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.png",
            "logo_png": "https://m.media-amazon.com/images/S/pv-target-images/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.png",
            "backdrop": "https://m.media-amazon.com/images/S/pv-target-images/cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc.jpg",
            "thumbnail": "https://m.media-amazon.com/images/S/pv-target-images/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.jpg",
            "has_poster": True,
            "has_logo": True,
            "has_backdrop": True,
        },
        "primevideo_url": "https://www.primevideo.com/-/ar/detail/0M1QP2ZSCW1HZOHASFENK2P9ZM",
        "primevideo_url_en": "https://www.primevideo.com/detail/0M1QP2ZSCW1HZOHASFENK2P9ZM",
        "first_seen": "2026-12-29T00:00:00Z",
        "last_seen": "2026-12-29T00:00:00Z",
        "removed_at": None,
        "is_prime": False,
    }


def test_export_writes_json_sqlite_feed_and_validates(tmp_path: Path):
    root = tmp_path
    (root / "schema").mkdir()
    repo_schema = Path(__file__).resolve().parents[1] / "schema"
    for path in repo_schema.glob("*.schema.json"):
        (root / "schema" / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    data_dir = root / "data"
    docs_data = root / "docs" / "data"
    state = empty_state()
    state["recent"] = [
        {
            "id": "0M1QP2ZSCW1HZOHASFENK2P9ZM",
            "kind": "title",
            "type": "MOVIE",
            "title_ar": "Verity - حقيقة",
            "title_en": "Verity",
            "detected_at": "2026-12-29T00:00:00Z",
            "message_ar": "عنوان جديد أُضيف إلى الفهرس",
        }
    ]
    export_outputs(
        data_dir=data_dir,
        docs_data_dir=docs_data,
        root=root,
        titles=[_title()],
        state=state,
    )
    catalog = json.loads((data_dir / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["count"] == 1
    assert catalog["titles"][0]["id"] == "0M1QP2ZSCW1HZOHASFENK2P9ZM"
    assert not (docs_data / "catalog.json").exists()
    assert (data_dir / "catalog.json").exists()
    assert (docs_data / "browse" / "index.json").exists()
    assert not (docs_data / "catalog").exists()
    slim = json.loads((docs_data / "titles" / "0M1QP2ZSCW1HZOHASFENK2P9ZM.json").read_text(encoding="utf-8"))
    assert "seasons" in slim
    assert "artwork" not in slim
    assert (data_dir / "release" / "manifest.json").exists()
    assert (root / "docs" / "feed.xml").exists()
    assert (root / "llms.txt").exists()
    db = data_dir / "primevideo.sqlite"
    conn = sqlite3.connect(db)
    try:
        row = conn.execute("SELECT title_en, type FROM titles").fetchone()
        assert row == ("Verity", "MOVIE")
        art = conn.execute("SELECT kind FROM artwork WHERE kind = 'poster'").fetchone()
        assert art[0] == "poster"
    finally:
        conn.close()
    result = validate_dataset(root)
    assert result["ok"] is True
    assert result["titles"] == 1
