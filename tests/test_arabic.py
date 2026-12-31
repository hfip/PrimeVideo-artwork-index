from primevideo_index.arabic import apply_arabic_detail, sanitize_arabic_fields
from primevideo_index.metadata import build_title_record
from primevideo_index.merge_records import merge_title_record
from primevideo_index.store import build_stats, catalog_entry


def test_build_title_record_does_not_copy_english_into_arabic_fields():
    record = build_title_record(
        listing={"listing_id": "0AAA"},
        detail_ar={
            "compact_id": "0AAA",
            "type": "MOVIE",
            "title": "Inception",
            "synopsis": "A thief who steals corporate secrets.",
            "genres": [{"id": "g1", "title_ar": "خيال علمي", "title_en": None}],
            "people": [],
            "images": {},
            "seasons": [],
        },
        detail_en={
            "compact_id": "0AAA",
            "type": "MOVIE",
            "title": "Inception",
            "synopsis": "A thief who steals corporate secrets.",
            "genres": [{"id": "g1", "title_ar": None, "title_en": "Sci-Fi"}],
            "people": [],
            "images": {},
            "seasons": [],
        },
    )
    assert record["title_ar"] is None
    assert record["title_en"] == "Inception"
    assert record["description_ar"] is None
    assert record["description_en"] == "A thief who steals corporate secrets."
    assert record["genres"][0]["title_ar"] == "خيال علمي"


def test_apply_arabic_detail_keeps_real_arabic_and_clears_english_copies():
    record = {
        "id": "0AAA",
        "type": "MOVIE",
        "title_ar": "Inception",
        "title_en": "Inception",
        "description_ar": "English synopsis",
        "description_en": "English synopsis",
        "genres": [{"id": "g1", "title_ar": "Sci-Fi", "title_en": "Sci-Fi"}],
        "seasons": [],
    }
    updated = apply_arabic_detail(
        record,
        {
            "title": "أبناء الرجال",
            "synopsis": "في عام 2027",
            "genres": [{"id": "g1", "title_ar": "خيال علمي"}],
        },
    )
    assert updated["title_ar"] == "أبناء الرجال"
    assert updated["description_ar"] == "في عام 2027"
    assert updated["genres"][0]["title_ar"] == "خيال علمي"
    assert updated["arabic_checked_at"]

    unchanged = apply_arabic_detail(
        {
            "id": "0BBB",
            "type": "MOVIE",
            "title_ar": "Wadjda",
            "title_en": "Wadjda",
            "description_ar": "English",
            "genres": [],
            "seasons": [],
        },
        {"title": "Wadjda", "synopsis": "English", "genres": []},
    )
    assert unchanged["title_ar"] is None
    assert unchanged["description_ar"] is None


def test_merge_keeps_arabic_when_newer_record_only_has_english():
    existing = {
        "id": "0AAA",
        "title_ar": "أبناء الرجال",
        "description_ar": "وصف عربي",
        "genres": [{"id": "g1", "title_ar": "دراما", "title_en": "Drama"}],
        "last_seen": "2026-12-30T00:00:00Z",
        "artwork": {},
        "seasons": [],
    }
    incoming = {
        "id": "0AAA",
        "title_ar": None,
        "title_en": "Children of Men",
        "description_ar": None,
        "description_en": "English",
        "genres": [{"id": "g1", "title_ar": None, "title_en": "Drama"}],
        "last_seen": "2026-12-31T00:00:00Z",
        "artwork": {},
        "seasons": [],
    }
    merged = merge_title_record(existing, incoming)
    assert merged["title_ar"] == "أبناء الرجال"
    assert merged["description_ar"] == "وصف عربي"
    assert merged["genres"][0]["title_ar"] == "دراما"
    assert merged["title_en"] == "Children of Men"


def test_stats_and_catalog_count_arabic_script_only():
    titles = [
        {
            "id": "0AAA",
            "type": "MOVIE",
            "title_ar": "أبناء الرجال",
            "title_en": "Children of Men",
            "description_ar": "وصف",
            "description_en": "Desc",
            "genres": [{"id": "g1", "title_ar": "دراما", "title_en": "Drama"}],
            "available": True,
            "episode_count": 0,
            "artwork": {},
        },
        {
            "id": "0BBB",
            "type": "MOVIE",
            "title_ar": "Inception",
            "title_en": "Inception",
            "description_ar": "English",
            "description_en": "English",
            "genres": [{"id": "g1", "title_ar": "خيال علمي", "title_en": "Sci-Fi"}],
            "available": True,
            "episode_count": 0,
            "artwork": {},
        },
    ]
    cleaned = [sanitize_arabic_fields(title) for title in titles]
    stats = build_stats(cleaned, generated_at="2026-12-31T00:00:00Z")
    assert stats["arabic_title_coverage"] == 1
    assert stats["arabic_synopsis_coverage"] == 1
    assert stats["arabic_genre_coverage"] == 2
    entry = catalog_entry(cleaned[1])
    assert entry["title_ar"] is None
    assert entry["genres_ar"] == ["خيال علمي"]
    assert entry["genres"] == ["خيال علمي"]
