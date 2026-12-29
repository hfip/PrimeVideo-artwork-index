from pathlib import Path

from primevideo_index.hydration import extract_hydration, html_attrs
from primevideo_index.discover import parse_listing_entities, next_listing_url, listing_region

FIXTURES = Path(__file__).parent / "fixtures"


def test_extract_hydration_and_html_attrs():
    html = (FIXTURES / "listing.html").read_text(encoding="utf-8")
    payload = extract_hydration(html)
    attrs = html_attrs(html)
    assert attrs["lang"] == "ar-ae"
    assert attrs["dir"] == "rtl"
    assert listing_region(payload) == "NA"
    assert next_listing_url(payload).endswith("/-/ar/storefront?page=2")


def test_parse_listing_entities_captures_poster_and_ids():
    html = (FIXTURES / "listing.html").read_text(encoding="utf-8")
    entities = parse_listing_entities(extract_hydration(html))
    assert {item["listing_id"] for item in entities} == {"B0HF4GRKLF", "B0HHZRQGK1"}
    movie = next(item for item in entities if item["listing_id"] == "B0HF4GRKLF")
    assert movie["type"] == "MOVIE"
    assert "pv-target-images/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" in movie["artwork"]["poster"]
