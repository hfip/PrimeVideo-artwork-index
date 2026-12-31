from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any


SHARD_NAME = re.compile(r"shard-(\d+)(?:-(\d+))?$")
API_ROOT = "https://api.github.com"
USER_AGENT = "primevideo-artwork-index-salvage"


class SalvageArtifactError(RuntimeError):
    """Raised when salvage cannot collect the artifacts it needs."""


def _request(url: str, token: str) -> urllib.request.Request:
    return urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )


def list_run_artifacts(
    repository: str,
    run_id: str,
    token: str,
    *,
    opener: Any = urllib.request.urlopen,
) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    page = 1
    total = None
    while True:
        url = (
            f"{API_ROOT}/repos/{repository}/actions/runs/{run_id}/artifacts"
            f"?per_page=100&page={page}"
        )
        with opener(_request(url, token)) as response:
            payload = json.loads(response.read().decode("utf-8"))
        batch = payload.get("artifacts") or []
        artifacts.extend(item for item in batch if isinstance(item, dict))
        if total is None:
            total = int(payload.get("total_count") or 0)
        if not batch or len(artifacts) >= total:
            break
        page += 1
        if page > 50:
            raise SalvageArtifactError(f"Artifact listing for run {run_id} exceeded 50 pages")
    if total is not None and len(artifacts) < total:
        raise SalvageArtifactError(
            f"Listed {len(artifacts)} of {total} artifacts for run {run_id}"
        )
    return artifacts


def select_merge_artifacts(
    artifacts: list[dict[str, Any]],
    *,
    expected_shards: int | None = None,
    strict: bool = False,
) -> list[dict[str, Any]]:
    prepared = None
    latest: dict[int, tuple[int, dict[str, Any]]] = {}
    for artifact in artifacts:
        if artifact.get("expired"):
            continue
        name = str(artifact.get("name") or "")
        if name == "prepared-state":
            prepared = artifact
            continue
        match = SHARD_NAME.fullmatch(name)
        if not match:
            continue
        shard = int(match.group(1))
        chunk = int(match.group(2) or 0)
        current = latest.get(shard)
        if current is None or chunk >= current[0]:
            latest[shard] = (chunk, artifact)
    if prepared is None:
        raise SalvageArtifactError("Missing prepared-state artifact")
    if not latest:
        raise SalvageArtifactError("No shard artifacts found")
    shard_span = expected_shards if expected_shards and expected_shards > 0 else max(latest) + 1
    missing = [index for index in range(shard_span) if index not in latest]
    if missing:
        message = "Missing shard artifacts: " + ", ".join(f"shard-{index}" for index in missing)
        if strict:
            raise SalvageArtifactError(message)
        print(f"Warning: {message}. Continuing with the shards that were downloaded.", file=sys.stderr)
    selected = [prepared]
    for shard in sorted(latest):
        selected.append(latest[shard][1])
    return selected


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def _download_zip(url: str, token: str, destination: Path, *, opener: Any = urllib.request.urlopen) -> None:
    request = _request(url, token)
    try:
        with opener(request) as response:
            destination.write_bytes(response.read())
            return
    except urllib.error.HTTPError as exc:
        if exc.code not in {301, 302, 303, 307, 308}:
            raise SalvageArtifactError(f"Artifact download failed: HTTP {exc.code}") from exc
        location = exc.headers.get("Location")
        if not location:
            raise SalvageArtifactError("Artifact download redirect missing Location") from exc
    # GitHub artifact zips redirect to a signed URL that must not receive the API token.
    # Follow any further redirects on that signed URL with the default opener.
    redirected = urllib.request.Request(location, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(redirected) as response:
        destination.write_bytes(response.read())


def github_opener() -> Any:
    return urllib.request.build_opener(_NoRedirect).open


def download_selected_artifacts(
    selected: list[dict[str, Any]],
    output_dir: Path,
    token: str,
    *,
    opener: Any = urllib.request.urlopen,
) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    downloaded: list[str] = []
    for artifact in selected:
        name = str(artifact.get("name") or "")
        artifact_id = artifact.get("id")
        archive_url = str(artifact.get("archive_download_url") or "")
        if not name or not artifact_id or not archive_url:
            raise SalvageArtifactError(f"Artifact entry is incomplete: {artifact!r}")
        target = output_dir / name
        target.mkdir(parents=True, exist_ok=True)
        zip_path = output_dir / f"{name}.zip"
        _download_zip(archive_url, token, zip_path, opener=opener)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(target)
        zip_path.unlink()
        downloaded.append(name)
    return downloaded


def verify_download_layout(output_dir: Path, selected_names: list[str]) -> None:
    prepared = output_dir / "prepared-state" / "state.json"
    if "prepared-state" in selected_names and not prepared.is_file():
        # download-artifact extracts a single named artifact into the path root.
        # This downloader always extracts into artifacts/<name>/, so state.json
        # must land at artifacts/prepared-state/state.json.
        nested = output_dir / "prepared-state" / "data" / "state.json"
        marker = output_dir / "prepared-state" / "stats.json"
        if nested.is_file():
            prepared.parent.mkdir(parents=True, exist_ok=True)
            nested.replace(prepared)
        elif marker.is_file():
            # Arabic enrichment uploads stats.json as the prepared marker.
            # Merge does not read crawl state from that artifact.
            pass
        else:
            raise SalvageArtifactError(f"prepared-state is missing state.json under {prepared.parent}")
    for name in selected_names:
        if name == "prepared-state":
            continue
        shard_dir = output_dir / name
        if not (shard_dir / "shard-result.json").is_file():
            raise SalvageArtifactError(f"{name} is missing shard-result.json")


def download_merge_artifacts(
    *,
    repository: str,
    run_id: str,
    token: str,
    output_dir: Path,
    opener: Any | None = None,
    expected_shards: int | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    opener = opener or github_opener()
    artifacts = list_run_artifacts(repository, run_id, token, opener=opener)
    selected = select_merge_artifacts(artifacts, expected_shards=expected_shards, strict=strict)
    names = download_selected_artifacts(selected, output_dir, token, opener=opener)
    verify_download_layout(output_dir, names)
    return {
        "run_id": str(run_id),
        "listed": len(artifacts),
        "downloaded": names,
        "prepared_state": str(output_dir / "prepared-state" / "state.json"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download prepared-state and the latest shard chunk for each shard.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--output", default="artifacts")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--expected-shards", type=int, default=None)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not args.repository:
        print("GITHUB_REPOSITORY is required", file=sys.stderr)
        return 1
    if not token:
        print("GITHUB_TOKEN is required", file=sys.stderr)
        return 1
    try:
        result = download_merge_artifacts(
            repository=args.repository,
            run_id=str(args.run_id),
            token=token,
            output_dir=Path(args.output),
            expected_shards=args.expected_shards,
            strict=args.strict,
        )
    except (SalvageArtifactError, urllib.error.URLError, zipfile.BadZipFile, OSError) as exc:
        print(f"Salvage artifact download failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"Downloaded {len(result['downloaded'])} artifacts from run {result['run_id']} "
            f"after listing {result['listed']}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
