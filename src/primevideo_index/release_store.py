from __future__ import annotations

import gzip
import hashlib
import json
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from primevideo_index.config import GITHUB_REPO, SQLITE_RELEASE_TAG
from primevideo_index.health import TITLE_DROP_THRESHOLD


RELEASE_DOWNLOAD_BASE = f"https://github.com/{GITHUB_REPO}/releases/download/{SQLITE_RELEASE_TAG}"
USER_AGENT = "primevideo-artwork-index-restore"


class RestoreError(RuntimeError):
    """Raised when previous full title records cannot be restored safely."""


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def expected_title_count(data_dir: Path) -> int:
    stats_path = data_dir / "stats.json"
    if not stats_path.exists():
        return 0
    try:
        stats = _read_json(stats_path)
    except (OSError, json.JSONDecodeError):
        return 0
    try:
        return int((stats or {}).get("total_titles") or 0)
    except (TypeError, ValueError):
        return 0


def is_full_title(record: Any) -> bool:
    return isinstance(record, dict) and record.get("id") is not None and (
        "seasons" in record or "artwork" in record or "description_ar" in record
    )


def load_local_full_titles(titles_dir: Path) -> dict[str, dict[str, Any]]:
    titles: dict[str, dict[str, Any]] = {}
    if not titles_dir.exists():
        return titles
    for path in titles_dir.glob("*.json"):
        try:
            payload = _read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if is_full_title(payload):
            titles[str(payload["id"])] = payload
    return titles


def title_count_is_safe(restored: int, expected: int, *, drop_threshold: float = TITLE_DROP_THRESHOLD) -> bool:
    if expected <= 0:
        return True
    if restored <= 0:
        return False
    return restored >= expected * (1.0 - float(drop_threshold))


def verify_release_dir(release_dir: Path) -> dict[str, Any]:
    manifest_path = release_dir / "manifest.json"
    if not manifest_path.exists():
        raise RestoreError(f"Missing release manifest: {manifest_path}")
    try:
        manifest = _read_json(manifest_path)
    except (OSError, json.JSONDecodeError) as exc:
        raise RestoreError(f"Corrupt release manifest: {exc}") from exc
    shards = manifest.get("shards") if isinstance(manifest, dict) else None
    if not isinstance(shards, list) or not shards:
        raise RestoreError("Release manifest has no shards")
    total = 0
    for shard in shards:
        if not isinstance(shard, dict) or not shard.get("name"):
            raise RestoreError("Release manifest contains an invalid shard entry")
        path = release_dir / str(shard["name"])
        if not path.exists():
            raise RestoreError(f"Missing release shard: {path.name}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        expected = str(shard.get("sha256") or "")
        if expected and digest != expected:
            raise RestoreError(f"Checksum mismatch for {path.name}")
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise RestoreError(f"Corrupt release shard {path.name}: {exc}") from exc
        if not isinstance(payload, list):
            raise RestoreError(f"Release shard {path.name} is not a title list")
        declared = shard.get("count")
        if declared is not None and int(declared) != len(payload):
            raise RestoreError(f"Release shard {path.name} count does not match its records")
        total += len(payload)
    from primevideo_index.bulk_store import verify_manifest_assets

    verify_manifest_assets(release_dir)
    manifest = dict(manifest)
    manifest["title_count"] = total
    return manifest


def extract_release_titles(release_dir: Path) -> dict[str, dict[str, Any]]:
    verify_release_dir(release_dir)
    titles: dict[str, dict[str, Any]] = {}
    manifest = _read_json(release_dir / "manifest.json")
    for shard in manifest.get("shards") or []:
        path = release_dir / str(shard["name"])
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            payload = json.load(handle)
        for record in payload:
            if is_full_title(record):
                titles[str(record["id"])] = record
    return titles


def write_title_files(titles_dir: Path, titles: dict[str, dict[str, Any]]) -> None:
    titles_dir.mkdir(parents=True, exist_ok=True)
    for title_id, record in titles.items():
        (titles_dir / f"{title_id}.json").write_text(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            destination.write_bytes(response.read())
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RestoreError(f"Unable to download {url}: {exc}") from exc


def download_release_shards(release_dir: Path, *, base_url: str = RELEASE_DOWNLOAD_BASE) -> dict[str, Any]:
    if release_dir.exists():
        for stale in release_dir.glob("*"):
            if stale.is_file():
                stale.unlink()
    release_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = release_dir / "manifest.json"
    _download(f"{base_url}/manifest.json", manifest_path)
    try:
        manifest = _read_json(manifest_path)
    except (OSError, json.JSONDecodeError) as exc:
        raise RestoreError(f"Downloaded release manifest is corrupt: {exc}") from exc
    shards = manifest.get("shards") if isinstance(manifest, dict) else None
    if not isinstance(shards, list) or not shards:
        raise RestoreError("Downloaded release manifest has no shards")
    for shard in shards:
        name = str((shard or {}).get("name") or "")
        if not name:
            raise RestoreError("Downloaded release manifest contains an invalid shard entry")
        _download(f"{base_url}/{name}", release_dir / name)
    for asset in manifest.get("assets") or []:
        asset_name = str((asset or {}).get("name") or "")
        if not asset_name:
            raise RestoreError("Downloaded release manifest contains an invalid asset entry")
        _download(f"{base_url}/{asset_name}", release_dir / asset_name)
    return verify_release_dir(release_dir)


def verify_remote_release(
    local_release_dir: Path,
    *,
    base_url: str = RELEASE_DOWNLOAD_BASE,
) -> dict[str, Any]:
    local = verify_release_dir(local_release_dir)
    with tempfile.TemporaryDirectory(prefix="primevideo-release-check-") as tmp:
        remote_path = Path(tmp) / "manifest.json"
        _download(f"{base_url}/manifest.json", remote_path)
        try:
            remote = _read_json(remote_path)
        except (OSError, json.JSONDecodeError) as exc:
            raise RestoreError(f"Published release manifest is corrupt: {exc}") from exc
    local_shards = {
        str(item.get("name")): str(item.get("sha256") or "")
        for item in local.get("shards") or []
        if isinstance(item, dict)
    }
    remote_shards = {
        str(item.get("name")): str(item.get("sha256") or "")
        for item in (remote.get("shards") or [])
        if isinstance(item, dict)
    }
    if local_shards != remote_shards:
        raise RestoreError("Published release shards do not match the local export")
    local_assets = {
        str(item.get("name")): str(item.get("sha256") or "")
        for item in local.get("assets") or []
        if isinstance(item, dict)
    }
    remote_assets = {
        str(item.get("name")): str(item.get("sha256") or "")
        for item in (remote.get("assets") or [])
        if isinstance(item, dict)
    }
    if local_assets != remote_assets:
        raise RestoreError("Published release assets do not match the local export")
    if int(local.get("title_count") or 0) <= 0:
        raise RestoreError("Published release contains no titles")
    return {
        "ok": True,
        "titles": int(local.get("title_count") or 0),
        "shards": len(local_shards),
    }


def ensure_full_titles(
    data_dir: Path,
    *,
    download: bool = True,
    base_url: str = RELEASE_DOWNLOAD_BASE,
) -> dict[str, Any]:
    """Restore full title records without publishing a smaller catalog.

    Preference order:
    1. Existing local full ``data/titles`` files, used during the transition
       while those files are still in git.
    2. Local ``data/release`` shards, if present and checksums match.
    3. Download ``data-latest`` shards and verify them.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    titles_dir = data_dir / "titles"
    release_dir = data_dir / "release"
    expected = expected_title_count(data_dir)
    local_titles = load_local_full_titles(titles_dir)
    if local_titles and title_count_is_safe(len(local_titles), expected):
        return {
            "source": "local-titles",
            "titles": len(local_titles),
            "expected": expected,
        }

    errors: list[str] = []
    restored: dict[str, dict[str, Any]] = {}
    source = ""
    if (release_dir / "manifest.json").exists():
        try:
            restored = extract_release_titles(release_dir)
            source = "local-release"
        except RestoreError as exc:
            errors.append(str(exc))
    if (not restored or not title_count_is_safe(len(restored), expected)) and download:
        try:
            download_release_shards(release_dir, base_url=base_url)
            restored = extract_release_titles(release_dir)
            source = "downloaded-release"
        except RestoreError as exc:
            errors.append(str(exc))

    if restored and title_count_is_safe(len(restored), expected):
        write_title_files(titles_dir, restored)
        return {
            "source": source,
            "titles": len(restored),
            "expected": expected,
        }

    if expected > 0:
        detail = "; ".join(errors) if errors else "no full title records were found"
        raise RestoreError(
            "Refusing to continue without the previous full title records. "
            f"Expected about {expected} titles, restored {len(restored) or len(local_titles)}. {detail}"
        )
    return {
        "source": "empty",
        "titles": 0,
        "expected": expected,
    }
