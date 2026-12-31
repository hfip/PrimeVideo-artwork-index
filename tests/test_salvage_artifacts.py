import io
import json
import zipfile
from pathlib import Path

import urllib.error

from primevideo_index.salvage_artifacts import (
    SalvageArtifactError,
    _download_zip,
    download_merge_artifacts,
    list_run_artifacts,
    select_merge_artifacts,
)


class _Response:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _artifact(artifact_id: int, name: str) -> dict:
    return {
        "id": artifact_id,
        "name": name,
        "expired": False,
        "archive_download_url": f"https://api.github.com/artifacts/{artifact_id}/zip",
    }


def test_list_run_artifacts_paginates_past_one_hundred():
    pages = {
        1: {"total_count": 121, "artifacts": [_artifact(i, f"shard-{i}") for i in range(100)]},
        2: {"total_count": 121, "artifacts": [_artifact(i, f"extra-{i}") for i in range(100, 121)]},
    }

    def opener(request):
        page = 2 if "page=2" in request.full_url else 1
        return _Response(json.dumps(pages[page]).encode("utf-8"))

    artifacts = list_run_artifacts("hfip/PrimeVideo-artwork-index", "52872257330", "token", opener=opener)
    assert len(artifacts) == 121
    assert artifacts[-1]["name"] == "extra-120"


def test_select_merge_artifacts_keeps_prepared_state_and_latest_chunk():
    artifacts = [_artifact(1, "prepared-state")]
    next_id = 2
    for shard in range(20):
        for chunk in range(1, 7):
            artifacts.append(_artifact(next_id, f"shard-{shard}-{chunk}"))
            next_id += 1
    selected = select_merge_artifacts(artifacts)
    names = [item["name"] for item in selected]
    assert names[0] == "prepared-state"
    assert names[1:] == [f"shard-{shard}-6" for shard in range(20)]
    assert len(names) == 21


def test_select_merge_artifacts_fails_when_a_shard_or_prepared_state_is_missing(capsys):
    try:
        select_merge_artifacts([_artifact(1, "shard-0-6"), _artifact(2, "shard-2-6")])
        raise AssertionError("expected missing prepared-state")
    except SalvageArtifactError as exc:
        assert "prepared-state" in str(exc)

    selected = select_merge_artifacts(
        [_artifact(1, "prepared-state"), _artifact(2, "shard-0-6"), _artifact(3, "shard-2-6")]
    )
    assert [item["name"] for item in selected] == ["prepared-state", "shard-0-6", "shard-2-6"]
    assert "Missing shard artifacts: shard-1" in capsys.readouterr().err

    selected = select_merge_artifacts(
        [_artifact(1, "prepared-state"), _artifact(2, "shard-0-6"), _artifact(3, "shard-1-6")],
        expected_shards=3,
    )
    assert [item["name"] for item in selected] == ["prepared-state", "shard-0-6", "shard-1-6"]
    assert "shard-2" in capsys.readouterr().err

    try:
        select_merge_artifacts(
            [_artifact(1, "prepared-state"), _artifact(2, "shard-0-6"), _artifact(3, "shard-2-6")],
            strict=True,
        )
        raise AssertionError("expected missing shard")
    except SalvageArtifactError as exc:
        assert "shard-1" in str(exc)


def _zip_bytes(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_download_merge_artifacts_writes_prepared_state_layout(tmp_path: Path):
    listing = {
        "total_count": 3,
        "artifacts": [
            _artifact(1, "prepared-state"),
            _artifact(2, "shard-0-1"),
            _artifact(3, "shard-0-2"),
        ],
    }
    payloads = {
        "https://api.github.com/repos/hfip/PrimeVideo-artwork-index/actions/runs/99/artifacts?per_page=100&page=1": json.dumps(listing).encode(),
        "https://api.github.com/artifacts/1/zip": _zip_bytes({"state.json": '{"pending_index_ids":[]}'}),
        "https://api.github.com/artifacts/3/zip": _zip_bytes({"shard-result.json": "{}", "titles/a.json": "{}"}),
    }

    def opener(request):
        return _Response(payloads[request.full_url])

    result = download_merge_artifacts(
        repository="hfip/PrimeVideo-artwork-index",
        run_id="99",
        token="token",
        output_dir=tmp_path / "artifacts",
        opener=opener,
    )
    assert result["listed"] == 3
    assert result["downloaded"] == ["prepared-state", "shard-0-2"]
    assert (tmp_path / "artifacts" / "prepared-state" / "state.json").is_file()
    assert (tmp_path / "artifacts" / "shard-0-2" / "shard-result.json").is_file()
    assert not (tmp_path / "artifacts" / "shard-0-1").exists()


def test_download_merge_artifacts_accepts_stats_prepared_marker(tmp_path: Path):
    listing = {
        "total_count": 2,
        "artifacts": [
            _artifact(1, "prepared-state"),
            _artifact(2, "shard-0-1"),
        ],
    }
    payloads = {
        "https://api.github.com/repos/hfip/PrimeVideo-artwork-index/actions/runs/99/artifacts?per_page=100&page=1": json.dumps(listing).encode(),
        "https://api.github.com/artifacts/1/zip": _zip_bytes({"stats.json": '{"total_titles": 1}'}),
        "https://api.github.com/artifacts/2/zip": _zip_bytes({"shard-result.json": "{}", "titles/a.json": "{}"}),
    }

    def opener(request):
        return _Response(payloads[request.full_url])

    result = download_merge_artifacts(
        repository="hfip/PrimeVideo-artwork-index",
        run_id="99",
        token="token",
        output_dir=tmp_path / "artifacts",
        opener=opener,
    )
    assert result["downloaded"] == ["prepared-state", "shard-0-1"]
    assert (tmp_path / "artifacts" / "prepared-state" / "stats.json").is_file()


def test_download_zip_follows_signed_redirect_without_api_token(monkeypatch, tmp_path: Path):
    seen = {}

    def opener(request):
        raise urllib.error.HTTPError(
            request.full_url,
            302,
            "Found",
            {"Location": "https://signed.example.test/artifact.zip"},
            None,
        )

    class _Resp:
        def read(self):
            return b"zip-bytes"

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def fake_urlopen(request):
        seen["url"] = request.full_url
        seen["auth"] = request.headers.get("Authorization")
        return _Resp()

    monkeypatch.setattr("primevideo_index.salvage_artifacts.urllib.request.urlopen", fake_urlopen)
    dest = tmp_path / "artifact.zip"
    _download_zip("https://api.github.com/artifacts/1/zip", "secret-token", dest, opener=opener)
    assert dest.read_bytes() == b"zip-bytes"
    assert seen["url"] == "https://signed.example.test/artifact.zip"
    assert seen["auth"] is None
