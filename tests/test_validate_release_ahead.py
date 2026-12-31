import json
from pathlib import Path

from primevideo_index.state import empty_state
from primevideo_index.store import export_outputs
from primevideo_index.validate import validate_dataset
from tests.test_export import _title


def _prepare(tmp_path: Path, titles: list[dict]) -> Path:
    root = tmp_path
    (root / "schema").mkdir()
    repo_schema = Path(__file__).resolve().parents[1] / "schema"
    for path in repo_schema.glob("*.schema.json"):
        (root / "schema" / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    export_outputs(
        data_dir=root / "data",
        docs_data_dir=root / "docs" / "data",
        root=root,
        titles=titles,
        state=empty_state(),
    )
    return root


def _extra_title() -> dict:
    title = _title()
    title["id"] = "0EXTRA00000000000000000001"
    title["title_en"] = "Extra"
    title["title_ar"] = "إضافي"
    title["primevideo_url"] = "https://www.primevideo.com/-/ar/detail/0EXTRA00000000000000000001"
    return title


def test_validate_allows_release_titles_ahead_of_committed_catalog(tmp_path: Path):
    root = _prepare(tmp_path, [_title()])
    extra = _extra_title()
    (root / "data" / "titles" / f"{extra['id']}.json").write_text(
        json.dumps(extra, ensure_ascii=False),
        encoding="utf-8",
    )

    result = validate_dataset(root)

    assert result["ok"] is True
    assert result["notices"]
    assert "superset of the committed catalog" in result["notices"][0]
    assert "catalog.json lists 1 titles, data/titles has 2" in result["notices"][0]


def test_validate_fails_when_release_is_missing_committed_titles(tmp_path: Path):
    root = _prepare(tmp_path, [_title(), _extra_title()])
    (root / "data" / "titles" / "0EXTRA00000000000000000001.json").unlink()

    result = validate_dataset(root)

    assert result["ok"] is False
    assert any("catalog ids missing title files" in error for error in result["errors"])


def test_validate_fails_when_release_checksum_does_not_match_manifest(tmp_path: Path):
    root = _prepare(tmp_path, [_title()])
    shard = next((root / "data" / "release").glob("titles-*.json.gz"))
    shard.write_bytes(shard.read_bytes() + b"corrupt")

    result = validate_dataset(root)

    assert result["ok"] is False
    assert any("Checksum mismatch" in error for error in result["errors"])
