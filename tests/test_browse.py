import json
from pathlib import Path

from primevideo_index.browse import has_arabic_metadata, normalize_search_text, search_prefixes, write_browse_indexes


def _card(title_id: str, title_ar: str, title_en: str, **extra):
    row = {
        "id": title_id,
        "title_ar": title_ar,
        "title_en": title_en,
        "year": extra.get("year", 2020),
        "type": extra.get("type", "MOVIE"),
        "poster": "https://example.test/poster.jpg",
        "has_poster": True,
        "has_logo": False,
        "has_backdrop": True,
        "artwork_complete": False,
        "available": True,
        "episode_count": extra.get("episode_count", 0),
        "genres_ar": extra.get("genres_ar", ["دراما"]),
        "genre_rows": extra.get("genre_rows", [{"id": "av_genre_drama", "title_ar": "دراما", "title_en": "Drama"}]),
        "description_ar": extra.get("description_ar"),
        "first_seen": extra.get("first_seen", "2026-12-31T00:00:00Z"),
        "primevideo_url": f"https://www.primevideo.com/detail/{title_id}",
    }
    return row


def test_arabic_search_normalization_unifies_letters():
    assert normalize_search_text("أبناء الرجال") == normalize_search_text("ابناء الرجال")
    assert normalize_search_text("كفرناحوم") == normalize_search_text("كفرناحوم")
    assert "اب" in search_prefixes("أبناء الرجال", "Children of Men")
    assert "ch" in search_prefixes("أبناء الرجال", "Children of Men")


def test_browse_indexes_page_filter_and_search(tmp_path: Path):
    titles = [
        _card("0AAA", "أبناء الرجال", "Children of Men", year=2007),
        _card("0BBB", "إنسبشن", "Inception", year=2010, type="MOVIE"),
        _card("0CCC", "A Series", "A Series", year=2010, type="SERIES", episode_count=8),
        _card("0DDD", "English Only", "English Only", year=2011, description_ar="وصف عربي"),
    ]
    manifest = write_browse_indexes(tmp_path, titles, "2026-12-31T00:00:00Z", titles)
    assert manifest["count"] == 4
    assert manifest["page_size"] == 50
    page = json.loads((tmp_path / "browse" / "pages" / "title" / "0001.json").read_text(encoding="utf-8"))
    assert len(page["titles"]) == 4
    assert {item["id"] for item in page["titles"]} == {"0AAA", "0BBB", "0CCC", "0DDD"}
    flags = {item["id"]: item.get("ar") for item in page["titles"]}
    assert flags["0AAA"] == 1
    assert flags["0DDD"] == 1
    assert flags["0CCC"] is None
    arabic_filter = json.loads((tmp_path / "browse" / "filters" / "arabic" / "index.json").read_text(encoding="utf-8"))
    assert arabic_filter["count"] == 3
    movies = json.loads((tmp_path / "browse" / "filters" / "type" / "MOVIE" / "index.json").read_text(encoding="utf-8"))
    assert movies["count"] == 3
    movie_page = json.loads((tmp_path / "browse" / "filters" / "type" / "MOVIE" / "0001.json").read_text(encoding="utf-8"))
    assert set(movie_page["ids"]) == {"0AAA", "0BBB", "0DDD"}
    assert (tmp_path / "browse" / "cards" / "0AAA.json").exists()
    genre_ids = json.loads((tmp_path / "browse" / "ids" / "genre" / "av_genre_drama" / "0001.json").read_text(encoding="utf-8"))
    assert set(genre_ids["ids"]) == {"0AAA", "0BBB", "0CCC", "0DDD"}
    search = json.loads((tmp_path / "browse" / "search" / "index.json").read_text(encoding="utf-8"))
    prefix_file = search["prefixes"]["ch"][0]
    payload = json.loads((tmp_path / "browse" / "search" / prefix_file).read_text(encoding="utf-8"))
    assert any(item["id"] == "0AAA" and item.get("ar") == 1 for item in payload["titles"])


def test_english_copied_into_title_ar_is_not_arabic_metadata():
    assert has_arabic_metadata({"title_ar": "Inception", "description_ar": "A thief"}) is False
    assert has_arabic_metadata({"title_ar": "إنسبشن"}) is True
    assert has_arabic_metadata({"title_ar": "Inception", "description_ar": "وصف"}) is True
