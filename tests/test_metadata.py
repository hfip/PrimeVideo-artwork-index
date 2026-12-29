from pathlib import Path

from primevideo_index.hydration import extract_hydration
from primevideo_index.metadata import build_title_record, parse_detail_page, runtime_to_seconds

FIXTURES = Path(__file__).parent / "fixtures"


def test_runtime_parser_handles_arabic_and_english():
    assert runtime_to_seconds("1 h 57 min") == 7020
    assert runtime_to_seconds("1 س 57 د") == 7020


def test_parse_and_merge_movie_details():
    ar = parse_detail_page(
        extract_hydration((FIXTURES / "detail_movie_ar.html").read_text(encoding="utf-8")),
        language="ar",
    )
    en = parse_detail_page(
        extract_hydration((FIXTURES / "detail_movie_en.html").read_text(encoding="utf-8")),
        language="en",
    )
    assert ar["title"] == "Verity - حقيقة"
    assert en["title"] == "Verity"
    assert ar["compact_id"] == "0M1QP2ZSCW1HZOHASFENK2P9ZM"
    record = build_title_record(listing={"listing_id": "B0HF4GRKLF"}, detail_ar=ar, detail_en=en)
    assert record["id"] == "0M1QP2ZSCW1HZOHASFENK2P9ZM"
    assert record["title_ar"] == "Verity - حقيقة"
    assert record["title_en"] == "Verity"
    assert record["type"] == "MOVIE"
    assert record["artwork"]["logo"].endswith(".png")
    assert record["imdb_score"] == 6
