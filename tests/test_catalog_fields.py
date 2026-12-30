import re
from pathlib import Path

from primevideo_index.store import compact_catalog_entry

APP = Path(__file__).resolve().parents[1] / "docs" / "app.js"


def test_compact_catalog_keeps_every_field_app_js_reads():
    source = APP.read_text(encoding="utf-8")
    fields = {
        "id",
        "title_ar",
        "title_en",
        "gti",
        "year",
        "rating",
        "genres",
        "type",
        "has_poster",
        "has_logo",
        "has_backdrop",
        "artwork_complete",
        "recent",
        "poster",
        "poster_fallback",
        "logo",
        "logo_png",
        "logo_fallback",
        "backdrop",
        "backdrop_fallback",
        "episode_count",
        "available",
        "imdb_score",
        "primevideo_url",
        "first_seen",
    }
    for field in fields:
        assert any(token in source for token in (f"item.{field}", f"entry.{field}", f"a.{field}", f"b.{field}"))
    sample = compact_catalog_entry(
        {
            "id": "0TEST",
            "gti": "amzn1.dv.gti.example",
            "type": "MOVIE",
            "type_ar": "فيلم",
            "title_ar": "عنوان",
            "title_en": "Title",
            "year": 2026,
            "genres": ["دراما"],
            "rating": "PG",
            "imdb_score": 7.1,
            "available": True,
            "poster": "https://example.test/poster.jpg",
            "poster_fallback": "https://example.test/poster2.jpg",
            "logo": "https://example.test/logo.png",
            "logo_png": "https://example.test/logo.png",
            "logo_fallback": "https://example.test/logo2.png",
            "backdrop": "https://example.test/back.jpg",
            "backdrop_fallback": "https://example.test/back2.jpg",
            "has_poster": True,
            "has_logo": True,
            "has_backdrop": True,
            "artwork_complete": True,
            "episode_count": 0,
            "primevideo_url": "https://www.primevideo.com/detail/0TEST",
            "first_seen": "2026-12-29T00:00:00Z",
            "recent": False,
        }
    )
    missing = sorted(field for field in fields if field not in sample)
    assert missing == []
