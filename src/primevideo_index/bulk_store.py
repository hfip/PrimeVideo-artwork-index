from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

from primevideo_index.release_store import (
    RELEASE_DOWNLOAD_BASE,
    RestoreError,
    _download,
    expected_title_count,
    load_local_full_titles,
    title_count_is_safe,
)
from primevideo_index.state import StateError, load_state, save_state


BULK_STATE_KEYS = ("resolved_ids", "titles", "listing_artwork")
CATALOG_ASSET = "catalog.json.gz"
STATE_BULK_ASSET = "state-bulk.json.gz"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(payload)
    temporary.replace(path)


def _atomic_write_json(path: Path, payload: Any) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    _atomic_write_bytes(path, raw.encode("utf-8"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _gzip_json(path: Path, payload: Any) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb", compresslevel=9) as handle:
        handle.write(raw)


def _read_gzip_json(path: Path) -> Any:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RestoreError(f"Corrupt gzip JSON {path.name}: {exc}") from exc


def state_has_bulk(state: dict[str, Any]) -> bool:
    return bool(state.get("resolved_ids")) or bool(state.get("titles"))


def slim_state(state: dict[str, Any]) -> dict[str, Any]:
    slim = {key: value for key, value in state.items() if key not in BULK_STATE_KEYS and not str(key).startswith("_")}
    slim["resolved_ids"] = {}
    slim["titles"] = {}
    slim["listing_artwork"] = {}
    slim["bulk_state"] = "data-latest"
    return slim


def bulk_state_payload(state: dict[str, Any]) -> dict[str, Any]:
    return {key: state.get(key) or {} for key in BULK_STATE_KEYS}


def catalog_count(catalog: Any) -> int:
    if not isinstance(catalog, dict):
        return 0
    titles = catalog.get("titles")
    if not isinstance(titles, list):
        return 0
    return len(titles)


def local_catalog_is_safe(data_dir: Path) -> bool:
    path = data_dir / "catalog.json"
    if not path.exists():
        return False
    try:
        catalog = _read_json(path)
    except (OSError, json.JSONDecodeError):
        return False
    return title_count_is_safe(catalog_count(catalog), expected_title_count(data_dir))


def _recent_ids(data_dir: Path) -> set[str]:
    path = data_dir / "recent.json"
    if not path.exists():
        return set()
    try:
        recent = _read_json(path)
    except (OSError, json.JSONDecodeError):
        return set()
    ids: set[str] = set()
    for item in (recent.get("items") or []) if isinstance(recent, dict) else []:
        if isinstance(item, dict) and item.get("kind") == "title" and item.get("id"):
            ids.add(str(item["id"]))
    return ids


def rebuild_catalog_from_titles(data_dir: Path) -> dict[str, Any] | None:
    from primevideo_index.store import catalog_entry

    titles = load_local_full_titles(data_dir / "titles")
    expected = expected_title_count(data_dir)
    if not titles or not title_count_is_safe(len(titles), expected):
        return None
    recent_ids = _recent_ids(data_dir)
    entries = [catalog_entry(title, recent_ids) for title in titles.values()]
    entries.sort(key=lambda item: ((item.get("title_ar") or ""), str(item.get("id") or "")))
    generated_at = ""
    stats_path = data_dir / "stats.json"
    if stats_path.exists():
        try:
            stats = _read_json(stats_path)
            generated_at = str((stats or {}).get("last_updated") or "")
        except (OSError, json.JSONDecodeError):
            generated_at = ""
    return {"generated_at": generated_at, "count": len(entries), "titles": entries}


def assemble_catalog_from_shards(catalog_dir: Path) -> dict[str, Any] | None:
    index_path = catalog_dir / "index.json"
    if not index_path.exists():
        return None
    try:
        index = _read_json(index_path)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(index, dict):
        return None
    titles: list[dict[str, Any]] = []
    for shard in index.get("shards") or []:
        if not isinstance(shard, dict) or not shard.get("file"):
            return None
        path = catalog_dir / str(shard["file"])
        try:
            payload = _read_json(path)
        except (OSError, json.JSONDecodeError):
            return None
        records = payload.get("titles") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            return None
        titles.extend(item for item in records if isinstance(item, dict))
    declared = index.get("count")
    if declared is not None and int(declared) != len(titles):
        return None
    titles.sort(key=lambda item: ((item.get("title_ar") or ""), str(item.get("id") or "")))
    return {
        "generated_at": index.get("generated_at") or "",
        "count": len(titles),
        "titles": titles,
    }


def rebuild_bulk_from_records(records: list[dict[str, Any]] | dict[str, dict[str, Any]]) -> dict[str, Any]:
    titles = records.values() if isinstance(records, dict) else records
    resolved: dict[str, str] = {}
    meta: dict[str, dict[str, Any]] = {}
    for record in titles:
        if not isinstance(record, dict) or not record.get("id"):
            continue
        title_id = str(record["id"])
        meta[title_id] = {
            "id": title_id,
            "type": record.get("type"),
            "title": record.get("title_ar") or record.get("title_en"),
            "listing_ids": [str(item) for item in record.get("listing_ids") or [title_id]],
            "indexed": True,
        }
        resolved[title_id] = title_id
        for alias in record.get("listing_ids") or []:
            resolved[str(alias)] = title_id
        for season in record.get("seasons") or []:
            if season.get("id"):
                resolved[str(season["id"])] = title_id
            for episode in season.get("episodes") or []:
                if episode.get("id"):
                    resolved[str(episode["id"])] = title_id
    return {"resolved_ids": resolved, "titles": meta, "listing_artwork": {}}


def rebuild_bulk_from_titles(data_dir: Path) -> dict[str, Any] | None:
    titles = load_local_full_titles(data_dir / "titles")
    expected = expected_title_count(data_dir)
    if not titles or not title_count_is_safe(len(titles), expected):
        return None
    return rebuild_bulk_from_records(titles)


def _manifest(release_dir: Path) -> dict[str, Any] | None:
    path = release_dir / "manifest.json"
    if not path.exists():
        return None
    try:
        payload = _read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise RestoreError(f"Corrupt release manifest: {exc}") from exc
    if not isinstance(payload, dict):
        raise RestoreError("Release manifest must be an object")
    return payload


def _asset_entry(manifest: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
    if not manifest:
        return None
    for item in manifest.get("assets") or []:
        if isinstance(item, dict) and item.get("name") == name:
            return item
    return None


def verify_release_asset(release_dir: Path, name: str, manifest: dict[str, Any] | None = None) -> Path:
    manifest = manifest if manifest is not None else _manifest(release_dir)
    entry = _asset_entry(manifest, name)
    path = release_dir / name
    if not path.exists():
        raise RestoreError(f"Missing release asset: {name}")
    if entry:
        expected = str(entry.get("sha256") or "")
        if expected and _sha256(path) != expected:
            raise RestoreError(f"Checksum mismatch for {name}")
        declared = entry.get("bytes")
        if declared is not None and int(declared) != path.stat().st_size:
            raise RestoreError(f"Byte size mismatch for {name}")
    _read_gzip_json(path)
    return path


def verify_manifest_assets(release_dir: Path) -> list[str]:
    manifest = _manifest(release_dir)
    if not manifest:
        return []
    assets = manifest.get("assets")
    if assets is None:
        return []
    if not isinstance(assets, list):
        raise RestoreError("Release manifest assets must be a list")
    verified: list[str] = []
    for item in assets:
        if not isinstance(item, dict) or not item.get("name"):
            raise RestoreError("Release manifest contains an invalid asset entry")
        name = str(item["name"])
        verify_release_asset(release_dir, name, manifest)
        verified.append(name)
    return verified


def _ensure_manifest(
    release_dir: Path,
    *,
    download: bool,
    base_url: str,
) -> dict[str, Any] | None:
    manifest = _manifest(release_dir)
    if manifest is not None:
        return manifest
    if not download:
        return None
    release_dir.mkdir(parents=True, exist_ok=True)
    _download(f"{base_url}/manifest.json", release_dir / "manifest.json")
    return _manifest(release_dir)


def _load_asset_payload(
    data_dir: Path,
    name: str,
    *,
    download: bool,
    base_url: str,
) -> Any | None:
    release_dir = data_dir / "release"
    errors: list[str] = []
    try:
        manifest = _ensure_manifest(release_dir, download=False, base_url=base_url)
    except RestoreError as exc:
        errors.append(str(exc))
        manifest = None
    local = release_dir / name
    if local.exists():
        try:
            verify_release_asset(release_dir, name, manifest)
            return _read_gzip_json(local)
        except RestoreError as exc:
            errors.append(str(exc))
    entry = _asset_entry(manifest, name)
    if entry is None and download:
        try:
            manifest = _ensure_manifest(release_dir, download=True, base_url=base_url)
            entry = _asset_entry(manifest, name)
        except RestoreError as exc:
            errors.append(str(exc))
            entry = None
    if entry is None:
        return None
    if download:
        try:
            _download(f"{base_url}/{name}", release_dir / name)
            verify_release_asset(release_dir, name, manifest)
            return _read_gzip_json(release_dir / name)
        except RestoreError as exc:
            errors.append(str(exc))
    if errors and not local.exists():
        return None
    return None


def ensure_catalog(
    data_dir: Path,
    *,
    download: bool = True,
    base_url: str = RELEASE_DOWNLOAD_BASE,
) -> dict[str, Any]:
    """Restore data/catalog.json without replacing a usable local catalog on failure."""
    data_dir.mkdir(parents=True, exist_ok=True)
    expected = expected_title_count(data_dir)
    if local_catalog_is_safe(data_dir):
        catalog = _read_json(data_dir / "catalog.json")
        return {"source": "local-catalog", "titles": catalog_count(catalog), "expected": expected}

    errors: list[str] = []
    rebuilt = rebuild_catalog_from_titles(data_dir)
    if rebuilt and title_count_is_safe(catalog_count(rebuilt), expected):
        _atomic_write_json(data_dir / "catalog.json", rebuilt)
        return {"source": "titles", "titles": catalog_count(rebuilt), "expected": expected}

    for label, directory in (("catalog-shards", data_dir / "catalog"), ("docs-catalog-shards", data_dir.parent / "docs" / "data" / "catalog")):
        assembled = assemble_catalog_from_shards(directory)
        if assembled and title_count_is_safe(catalog_count(assembled), expected):
            _atomic_write_json(data_dir / "catalog.json", assembled)
            return {"source": label, "titles": catalog_count(assembled), "expected": expected}
        if assembled:
            errors.append(f"{label} restored {catalog_count(assembled)} titles")

    downloaded = _load_asset_payload(data_dir, CATALOG_ASSET, download=download, base_url=base_url)
    if isinstance(downloaded, dict) and title_count_is_safe(catalog_count(downloaded), expected):
        _atomic_write_json(data_dir / "catalog.json", downloaded)
        return {"source": "release-catalog", "titles": catalog_count(downloaded), "expected": expected}
    if downloaded is not None:
        errors.append("downloaded catalog.json.gz was incomplete")

    if expected > 0:
        detail = "; ".join(errors) if errors else "no catalog source was available"
        raise RestoreError(
            "Refusing to continue without the previous catalog. "
            f"Expected about {expected} titles. {detail}"
        )
    return {"source": "empty", "titles": 0, "expected": expected}


def _merge_bulk(state: dict[str, Any], bulk: dict[str, Any]) -> None:
    for key in BULK_STATE_KEYS:
        incoming = bulk.get(key) if isinstance(bulk.get(key), dict) else {}
        current = state.get(key) if isinstance(state.get(key), dict) else {}
        if not incoming:
            continue
        if not current:
            state[key] = dict(incoming)
            continue
        merged = dict(incoming)
        merged.update(current)
        state[key] = merged


def ensure_bulk_state(
    data_dir: Path,
    *,
    download: bool = True,
    base_url: str = RELEASE_DOWNLOAD_BASE,
) -> dict[str, Any]:
    """Restore bulky crawl maps into state.json. A failed restore leaves the previous file unchanged."""
    state_path = data_dir / "state.json"
    expected = expected_title_count(data_dir)
    if not state_path.exists():
        if expected > 0:
            raise RestoreError(
                "Refusing to continue without crawl state. "
                "data/state.json is missing and the previous catalog is not empty."
            )
        return {"source": "empty", "resolved_ids": 0, "expected": expected}

    original = state_path.read_bytes()
    try:
        state = load_state(state_path)
    except StateError as exc:
        raise RestoreError(str(exc)) from exc

    if state_has_bulk(state):
        return {
            "source": "local-state",
            "resolved_ids": len(state.get("resolved_ids") or {}),
            "expected": expected,
        }

    source = ""
    bulk = _load_asset_payload(data_dir, STATE_BULK_ASSET, download=download, base_url=base_url)
    if isinstance(bulk, dict) and (bulk.get("resolved_ids") or bulk.get("titles")):
        _merge_bulk(state, bulk)
        source = "release-state"
    if not state_has_bulk(state):
        rebuilt = rebuild_bulk_from_titles(data_dir)
        if rebuilt:
            _merge_bulk(state, rebuilt)
            source = "titles"
    if expected > 0 and not state_has_bulk(state):
        raise RestoreError(
            "Refusing to continue without the previous resolved ids and title index. "
            "The committed crawl state was left unchanged."
        )

    temporary = state_path.with_name(state_path.name + ".restore")
    try:
        save_state(temporary, state)
        temporary.replace(state_path)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        state_path.write_bytes(original)
        raise
    restored = load_state(state_path)
    if expected > 0 and not state_has_bulk(restored):
        state_path.write_bytes(original)
        raise RestoreError("Restored crawl state was incomplete; the previous state file was kept.")
    return {
        "source": source or "local-state",
        "resolved_ids": len(restored.get("resolved_ids") or {}),
        "listing_artwork": len(restored.get("listing_artwork") or {}),
        "expected": expected,
    }


def ensure_working_dataset(
    data_dir: Path,
    *,
    download: bool = True,
    base_url: str = RELEASE_DOWNLOAD_BASE,
) -> dict[str, Any]:
    catalog = ensure_catalog(data_dir, download=download, base_url=base_url)
    state = ensure_bulk_state(data_dir, download=download, base_url=base_url)
    return {"catalog": catalog, "state": state}


def write_bulk_release_assets(data_dir: Path) -> dict[str, Any]:
    """Write catalog.json.gz and state-bulk.json.gz and record them on the release manifest."""
    catalog_path = data_dir / "catalog.json"
    state_path = data_dir / "state.json"
    release_dir = data_dir / "release"
    if not catalog_path.exists():
        raise RestoreError("Cannot publish catalog.json.gz because data/catalog.json is missing")
    if not state_path.exists():
        raise RestoreError("Cannot publish state-bulk.json.gz because data/state.json is missing")
    try:
        state = load_state(state_path)
    except StateError as exc:
        raise RestoreError(str(exc)) from exc
    expected = expected_title_count(data_dir)
    if expected > 0 and not state_has_bulk(state):
        raise RestoreError("Refusing to publish slim crawl state; bulky maps were not restored")
    catalog = _read_json(catalog_path)
    if expected > 0 and not title_count_is_safe(catalog_count(catalog), expected):
        raise RestoreError("Refusing to publish an incomplete catalog.json.gz")

    release_dir.mkdir(parents=True, exist_ok=True)
    catalog_asset = release_dir / CATALOG_ASSET
    state_asset = release_dir / STATE_BULK_ASSET
    _gzip_json(catalog_asset, catalog)
    _gzip_json(state_asset, bulk_state_payload(state))
    manifest = _manifest(release_dir) or {"generated_at": "", "shards": []}
    manifest["assets"] = [
        {
            "name": CATALOG_ASSET,
            "sha256": _sha256(catalog_asset),
            "bytes": catalog_asset.stat().st_size,
        },
        {
            "name": STATE_BULK_ASSET,
            "sha256": _sha256(state_asset),
            "bytes": state_asset.stat().st_size,
        },
    ]
    _atomic_write_json(release_dir / "manifest.json", manifest)
    verify_manifest_assets(release_dir)
    return manifest


def prepare_git_dataset(data_dir: Path) -> dict[str, Any]:
    """Publish bulky files as release assets and leave a slim state.json for git."""
    if not local_catalog_is_safe(data_dir):
        ensure_catalog(data_dir, download=False)
    state_path = data_dir / "state.json"
    if not state_path.exists():
        raise RestoreError("Cannot prepare git data without data/state.json")
    original = state_path.read_bytes()
    try:
        state = load_state(state_path)
    except StateError as exc:
        raise RestoreError(str(exc)) from exc
    expected = expected_title_count(data_dir)
    if expected > 0 and not state_has_bulk(state):
        ensure_bulk_state(data_dir, download=False)
        state = load_state(state_path)
    if expected > 0 and not state_has_bulk(state):
        state_path.write_bytes(original)
        raise RestoreError("Refusing to slim crawl state before bulky maps are available")
    manifest = write_bulk_release_assets(data_dir)
    slim = slim_state(state)
    try:
        _atomic_write_json(state_path, slim)
    except Exception:
        state_path.write_bytes(original)
        raise
    written = _read_json(state_path)
    if expected > 0 and state_has_bulk(written):
        state_path.write_bytes(original)
        raise RestoreError("Slim crawl state still contained bulky maps; the previous state file was kept.")
    if not written.get("pending_index_ids") and state.get("pending_index_ids"):
        state_path.write_bytes(original)
        raise RestoreError("Slim crawl state dropped the pending queue; the previous state file was kept.")
    return {
        "slim_state_bytes": state_path.stat().st_size,
        "assets": [item["name"] for item in manifest.get("assets") or []],
        "pending_index_ids": len(written.get("pending_index_ids") or []),
    }
