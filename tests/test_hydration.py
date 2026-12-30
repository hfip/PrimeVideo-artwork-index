from pathlib import Path

from primevideo_index.hydration import extract_hydration, html_attrs
from primevideo_index.discover import (
    browse_next_url,
    browse_next_url_from_container,
    extract_related_detail_ids,
    listing_region,
    next_listing_url,
    parse_listing_entities,
)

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


def test_browse_next_url_uses_html_pagination_tokens():
    url = browse_next_url_from_container(
        {
            "paginationServiceToken": "token123",
            "paginationTargetId": "target123",
            "paginationStartIndex": 20,
            "estimatedTotal": 40,
            "entities": [{"titleID": "B00TEST"}],
        },
        "ar",
    )
    assert url is not None
    assert url.startswith("/-/ar/browse?")
    assert "paginationStartIndex=20" in url


def test_browse_next_url_advances_past_repeated_start_index():
    payload = {
        "init": {
            "preparations": {
                "body": {
                    "containers": [
                        {
                            "paginationServiceToken": "token123",
                            "paginationTargetId": "target123",
                            "paginationStartIndex": 20,
                            "estimatedTotal": 60,
                            "entities": [{"titleID": "B00TEST"}] * 20,
                        }
                    ]
                }
            }
        }
    }
    nxt = browse_next_url(
        payload,
        "https://www.primevideo.com/-/ar/browse?paginationStartIndex=20&paginationTargetId=target123",
    )
    assert nxt is not None
    assert "paginationStartIndex=40" in nxt


def test_extract_related_detail_ids_from_links():
    payload = {
        "init": {
            "preparations": {
                "body": {
                    "btf": {
                        "state": {
                            "containers": {
                                "x": [
                                    {
                                        "entities": [
                                            {"link": {"url": "/-/ar/detail/0RELATEDTITLEID0001"}}
                                        ]
                                    }
                                ]
                            }
                        }
                    }
                }
            }
        }
    }
    assert "0RELATEDTITLEID0001" in extract_related_detail_ids(payload)


def test_extract_related_detail_ids_skips_episodes():
    payload = {
        "entities": [
            {"entityType": "Episode", "titleID": "0EPISODETITLEID00000001"},
            {"entityType": "Movie", "titleID": "0MOVIETITLEID000000001"},
        ]
    }
    found = extract_related_detail_ids(payload)
    assert "0MOVIETITLEID000000001" in found
    assert "0EPISODETITLEID00000001" not in found
