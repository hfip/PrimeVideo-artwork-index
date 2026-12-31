import json
from pathlib import Path

import pytest

from primevideo_index.release_store import (
    RestoreError,
    ensure_full_titles,
    extract_release_titles,
    verify_release_dir,
    verify_remote_release,
)
from primevideo_index.store import write_release_shards


def _title(title_id: str) -> dict:
    return {
        "id": title_id,
        "type": "MOVIE",
        "title_ar": "عنوان",
        "title_en": "Title",
        "description_ar": "وصف",
        "description_en": "Desc",
        "seasons": [],
        "artwork": {"poster": "https://example.test/poster.jpg"},
    }


def test_restore_prefers_local_full_titles(tmp_path: Path):
    data_dir = tmp_path / "data"
    titles_dir = data_dir / "titles"
    titles_dir.mkdir(parents=True)
    (data_dir / "stats.json").write_text(json.dumps({"total_titles": 1}), encoding="utf-8")
    (titles_dir / "0AAA.json").write_text(json.dumps(_title("0AAA")), encoding="utf-8")
    result = ensure_full_titles(data_dir, download=False)
    assert result["source"] == "local-titles"
    assert result["titles"] == 1


def test_restore_extracts_verified_release_shards(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "stats.json").write_text(json.dumps({"total_titles": 2}), encoding="utf-8")
    write_release_shards(data_dir / "release", [_title("0AAA"), _title("0BBB")], "2026-12-30T00:00:00Z")
    result = ensure_full_titles(data_dir, download=False)
    assert result["source"] == "local-release"
    assert result["titles"] == 2
    restored = extract_release_titles(data_dir / "release")
    assert set(restored) == {"0AAA", "0BBB"}
    assert (data_dir / "titles" / "0AAA.json").exists()


def test_restore_refuses_corrupt_or_short_release(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "stats.json").write_text(json.dumps({"total_titles": 10}), encoding="utf-8")
    write_release_shards(data_dir / "release", [_title("0AAA")], "2026-12-30T00:00:00Z")
    with pytest.raises(RestoreError, match="Refusing to continue"):
        ensure_full_titles(data_dir, download=False)


def test_verify_release_dir_detects_checksum_mismatch(tmp_path: Path):
    release_dir = tmp_path / "release"
    write_release_shards(release_dir, [_title("0AAA")], "2026-12-30T00:00:00Z")
    shard = next(release_dir.glob("titles-*.json.gz"))
    shard.write_bytes(shard.read_bytes() + b"corrupt")
    with pytest.raises(RestoreError, match="Checksum mismatch"):
        verify_release_dir(release_dir)


def test_verify_remote_release_does_not_write_into_data_dir(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    release_dir = data_dir / "release"
    write_release_shards(release_dir, [_title("0AAA")], "2026-12-30T00:00:00Z")
    manifest = (release_dir / "manifest.json").read_text(encoding="utf-8")

    def fake_download(url: str, destination: Path) -> None:
        destination.write_text(manifest, encoding="utf-8")

    monkeypatch.setattr("primevideo_index.release_store._download", fake_download)
    result = verify_remote_release(release_dir, base_url="https://example.test/data-latest")
    assert result["ok"] is True
    assert not (data_dir / "release-remote-check").exists()


def test_compact_catalog_is_not_treated_as_full_titles(tmp_path: Path):
    data_dir = tmp_path / "data"
    titles_dir = data_dir / "titles"
    titles_dir.mkdir(parents=True)
    (data_dir / "stats.json").write_text(json.dumps({"total_titles": 1}), encoding="utf-8")
    (titles_dir / "0AAA.json").write_text(json.dumps({"id": "0AAA", "title_ar": "عنوان"}), encoding="utf-8")
    with pytest.raises(RestoreError, match="Refusing to continue"):
        ensure_full_titles(data_dir, download=False)
