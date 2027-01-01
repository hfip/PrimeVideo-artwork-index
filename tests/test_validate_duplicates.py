import time
from pathlib import Path

from primevideo_index.validate import sanity_check_dataset


def _catalog_title(title_id: str) -> dict:
    return {
        "id": title_id,
        "available": True,
        "type": "MOVIE",
        "episode_count": 0,
        "has_poster": True,
        "has_logo": False,
        "has_backdrop": True,
    }


def _stats(count: int) -> dict:
    return {
        "total_titles": count,
        "available_titles": count,
        "unavailable_titles": 0,
        "movies": count,
        "series": 0,
        "programs": 0,
        "episodes": 0,
        "poster_coverage": count,
        "logo_coverage": 0,
        "backdrop_coverage": count,
    }


def test_sanity_check_reports_duplicate_catalog_and_title_ids():
    catalog = {
        "count": 2,
        "titles": [_catalog_title("dup"), _catalog_title("dup")],
    }
    titles = [{"id": "dup"}, {"id": "dup"}]
    errors = sanity_check_dataset(
        catalog=catalog,
        stats=_stats(2),
        recent={"count": 0, "items": []},
        titles=titles,
        title_paths=[Path("dup.json"), Path("dup.json")],
    )
    assert any("catalog.json has duplicate ids" in error for error in errors)
    assert any("titles/*.json has duplicate ids" in error for error in errors)


def test_sanity_check_duplicate_scan_stays_linear_for_large_catalogs():
    count = 20000
    catalog_titles = [_catalog_title(f"id{index:05d}") for index in range(count)]
    titles = [{"id": item["id"]} for item in catalog_titles]
    paths = [Path(f"{item['id']}.json") for item in catalog_titles]
    started = time.perf_counter()
    errors = sanity_check_dataset(
        catalog={"count": count, "titles": catalog_titles},
        stats=_stats(count),
        recent={"count": 0, "items": []},
        titles=titles,
        title_paths=paths,
    )
    elapsed = time.perf_counter() - started
    assert errors == []
    assert elapsed < 2.0
