import gzip
import json
from pathlib import Path

import pytest

from primevideo_index.bulk_store import (
    RestoreError,
    ensure_bulk_state,
    ensure_catalog,
    prepare_git_dataset,
    slim_state,
    write_bulk_release_assets,
)
from primevideo_index.store import write_release_shards


def _title(title_id: str) -> dict:
    return {
        "id": title_id,
        "type": "MOVIE",
        "title_ar": "عنوان",
        "title_en": "Title",
        "listing_ids": [title_id, "B00TEST"],
        "seasons": [],
        "artwork": {"poster": "https://example.test/poster.jpg"},
    }


def _write_stats(data_dir: Path, count: int) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "stats.json").write_text(json.dumps({"total_titles": count}), encoding="utf-8")


def _write_titles(data_dir: Path, *title_ids: str) -> None:
    titles_dir = data_dir / "titles"
    titles_dir.mkdir(parents=True, exist_ok=True)
    for title_id in title_ids:
        (titles_dir / f"{title_id}.json").write_text(json.dumps(_title(title_id)), encoding="utf-8")


def test_ensure_catalog_rebuilds_from_restored_titles(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 1)
    _write_titles(data_dir, "0AAA")
    result = ensure_catalog(data_dir, download=False)
    catalog = json.loads((data_dir / "catalog.json").read_text(encoding="utf-8"))
    assert result["source"] == "titles"
    assert catalog["count"] == 1
    assert catalog["titles"][0]["id"] == "0AAA"


def test_ensure_catalog_assembles_committed_shards_when_titles_are_absent(tmp_path: Path):
    data_dir = tmp_path / "data"
    shard_dir = data_dir / "catalog"
    shard_dir.mkdir(parents=True)
    _write_stats(data_dir, 1)
    (shard_dir / "index.json").write_text(
        json.dumps({"generated_at": "2026-12-31T00:00:00Z", "count": 1, "shards": [{"id": "0a", "file": "0a.json", "count": 1}]}),
        encoding="utf-8",
    )
    (shard_dir / "0a.json").write_text(
        json.dumps({"titles": [{"id": "0AAA", "title_ar": "عنوان"}]}),
        encoding="utf-8",
    )
    result = ensure_catalog(data_dir, download=False)
    assert result["source"] == "catalog-shards"
    catalog = json.loads((data_dir / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["titles"][0]["id"] == "0AAA"


def test_failed_catalog_restore_does_not_write_an_empty_catalog(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 4)
    with pytest.raises(RestoreError, match="Refusing to continue without the previous catalog"):
        ensure_catalog(data_dir, download=False)
    assert not (data_dir / "catalog.json").exists()


def test_missing_state_is_not_replaced_with_an_empty_file(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 2)
    with pytest.raises(RestoreError, match="without crawl state"):
        ensure_bulk_state(data_dir, download=False)
    assert not (data_dir / "state.json").exists()


def test_slim_state_restore_rebuilds_resolved_ids_and_keeps_the_queue(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 1)
    _write_titles(data_dir, "0AAA")
    state = {
        "pending_index_ids": ["0PENDING"],
        "first_seen": {"0AAA": "2026-12-01T00:00:00Z"},
        "resolved_ids": {},
        "titles": {},
        "listing_artwork": {},
        "bulk_state": "data-latest",
    }
    (data_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    result = ensure_bulk_state(data_dir, download=False)
    restored = json.loads((data_dir / "state.json").read_text(encoding="utf-8"))
    assert result["source"] == "titles"
    assert restored["pending_index_ids"] == ["0PENDING"]
    assert restored["first_seen"]["0AAA"] == "2026-12-01T00:00:00Z"
    assert restored["resolved_ids"]["0AAA"] == "0AAA"
    assert restored["resolved_ids"]["B00TEST"] == "0AAA"


def test_failed_bulk_restore_keeps_the_previous_state_bytes(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 3)
    original = json.dumps({"pending_index_ids": ["0KEEP"], "resolved_ids": {}, "titles": {}, "listing_artwork": {}})
    (data_dir / "state.json").write_text(original, encoding="utf-8")
    with pytest.raises(RestoreError, match="previous resolved ids"):
        ensure_bulk_state(data_dir, download=False)
    assert (data_dir / "state.json").read_text(encoding="utf-8") == original


def test_corrupt_state_bulk_asset_does_not_wipe_state(tmp_path: Path):
    data_dir = tmp_path / "data"
    release_dir = data_dir / "release"
    release_dir.mkdir(parents=True)
    _write_stats(data_dir, 1)
    original = json.dumps({"pending_index_ids": ["0KEEP"], "resolved_ids": {}, "titles": {}})
    (data_dir / "state.json").write_text(original, encoding="utf-8")
    (release_dir / "manifest.json").write_text(
        json.dumps(
            {
                "generated_at": "2026-12-31T00:00:00Z",
                "shards": [],
                "assets": [{"name": "state-bulk.json.gz", "sha256": "0" * 64, "bytes": 4}],
            }
        ),
        encoding="utf-8",
    )
    (release_dir / "state-bulk.json.gz").write_bytes(b"nope")
    with pytest.raises(RestoreError, match="previous resolved ids"):
        ensure_bulk_state(data_dir, download=False)
    assert (data_dir / "state.json").read_text(encoding="utf-8") == original


def test_prepare_git_dataset_publishes_assets_and_slims_state(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 1)
    _write_titles(data_dir, "0AAA")
    ensure_catalog(data_dir, download=False)
    write_release_shards(data_dir / "release", [_title("0AAA")], "2026-12-31T00:00:00Z")
    state = {
        "pending_index_ids": ["0PENDING"],
        "resolved_ids": {"0AAA": "0AAA"},
        "titles": {"0AAA": {"id": "0AAA", "indexed": True}},
        "listing_artwork": {"0AAA": {"poster": "https://example.test/poster.jpg"}},
        "first_seen": {"0AAA": "2026-12-01T00:00:00Z"},
    }
    (data_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    result = prepare_git_dataset(data_dir)
    slim = json.loads((data_dir / "state.json").read_text(encoding="utf-8"))
    assert result["assets"] == ["catalog.json.gz", "state-bulk.json.gz"]
    assert slim["resolved_ids"] == {}
    assert slim["listing_artwork"] == {}
    assert slim["pending_index_ids"] == ["0PENDING"]
    assert slim["bulk_state"] == "data-latest"
    with gzip.open(data_dir / "release" / "state-bulk.json.gz", "rt", encoding="utf-8") as handle:
        bulk = json.load(handle)
    assert bulk["resolved_ids"]["0AAA"] == "0AAA"
    assert bulk["listing_artwork"]["0AAA"]["poster"] == "https://example.test/poster.jpg"
    manifest = json.loads((data_dir / "release" / "manifest.json").read_text(encoding="utf-8"))
    assert {item["name"] for item in manifest["assets"]} == {"catalog.json.gz", "state-bulk.json.gz"}


def test_prepare_git_dataset_refuses_to_slim_unrestored_state(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 2)
    (data_dir / "catalog.json").write_text(json.dumps({"count": 2, "titles": [{"id": "0AAA"}, {"id": "0BBB"}]}), encoding="utf-8")
    original = json.dumps({"pending_index_ids": ["0KEEP"], "resolved_ids": {}, "titles": {}})
    (data_dir / "state.json").write_text(original, encoding="utf-8")
    with pytest.raises(RestoreError):
        prepare_git_dataset(data_dir)
    assert (data_dir / "state.json").read_text(encoding="utf-8") == original


def test_slim_state_drops_only_bulky_maps():
    slim = slim_state(
        {
            "pending_index_ids": ["0AAA"],
            "resolved_ids": {"0AAA": "0AAA"},
            "titles": {"0AAA": {"id": "0AAA"}},
            "listing_artwork": {"0AAA": {"poster": "x"}},
            "first_seen": {"0AAA": "2026-12-01T00:00:00Z"},
        }
    )
    assert slim["pending_index_ids"] == ["0AAA"]
    assert slim["first_seen"]["0AAA"] == "2026-12-01T00:00:00Z"
    assert slim["resolved_ids"] == {}
    assert "0AAA" not in slim["titles"]


def test_write_bulk_release_assets_requires_full_state(tmp_path: Path):
    data_dir = tmp_path / "data"
    _write_stats(data_dir, 1)
    (data_dir / "catalog.json").write_text(json.dumps({"count": 1, "titles": [{"id": "0AAA"}]}), encoding="utf-8")
    (data_dir / "state.json").write_text(json.dumps({"resolved_ids": {}, "titles": {}}), encoding="utf-8")
    with pytest.raises(RestoreError, match="slim crawl state"):
        write_bulk_release_assets(data_dir)
