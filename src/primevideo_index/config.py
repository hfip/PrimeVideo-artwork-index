from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BASE_URL = "https://www.primevideo.com"
ROBOTS_URL = f"{BASE_URL}/robots.txt"
DEFAULT_PAUSE = 0.28
DEFAULT_BACKFILL_TITLES = 80
DEFAULT_DAILY_TITLES = 200
DEFAULT_WORKERS = 4
RECENT_LIMIT = 250
FEED_LIMIT = 100
CHECKPOINT_EVERY = 10
GITHUB_REPO = "hfip/PrimeVideo-artwork-index"
SQLITE_RELEASE_TAG = "data-latest"
SQLITE_RELEASE_ASSET = "primevideo.sqlite.gz"
SQLITE_RELEASE_URL = (
    f"https://github.com/{GITHUB_REPO}/releases/download/{SQLITE_RELEASE_TAG}/{SQLITE_RELEASE_ASSET}"
)
DASHBOARD_URL = "https://hfip.github.io/PrimeVideo-artwork-index/"
FEED_URL = "https://hfip.github.io/PrimeVideo-artwork-index/feed.xml"
MAX_RESOLVE_ATTEMPTS = 3
GAP_RETRY_DAYS = 7
UNAVAILABLE_RETRY_DAYS = 7
DEFAULT_TIME_BUDGET_MINUTES = 0
DEFAULT_CONNECT_TIMEOUT = 10.0
DEFAULT_READ_TIMEOUT = 40.0
DEFAULT_HTTP_RETRIES = 5
MAX_ATTEMPTS_PER_URL = 12
PERMANENT_HTTP_STATUSES = frozenset({400, 404})
MAX_LISTING_PAGES = 200
MAX_BROWSE_PAGES = 40
LISTING_SATURATION_PAGES = 300
MAX_EPISODES_PER_SEASON_HTML = 24
SMOKE_TITLE_ID = "B0HF4GRKLF"

# Public HTML listing paths. /api and /search are disallowed by robots.txt.
LISTING_PATHS = (
    "/storefront",
    "/movie",
    "/tv",
    "/kids",
    "/categories",
    "/store",
    "/collection/newandupcoming",
)
GENRE_SLUGS = (
    "action",
    "anime",
    "comedy",
    "documentary",
    "drama",
    "fantasy",
    "historical",
    "horror",
    "romance",
    "science-fiction",
    "suspense",
)

LANGUAGE_PROFILES = {
    "ar": {
        "path_prefix": "/-/ar",
        "query": "language=ar_AE",
        "accept_language": "ar-SA,ar;q=0.9,en;q=0.6",
    },
    "en": {
        "path_prefix": "",
        "query": "language=en_US",
        "accept_language": "en-US,en;q=0.9",
    },
}


def repo_root() -> Path:
    env = os.environ.get("PRIMEVIDEO_INDEX_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    # src/primevideo_index/config.py -> repo root
    return here.parents[2]


@dataclass
class Settings:
    root: Path
    data_dir: Path
    docs_data_dir: Path
    mode: str = "backfill"
    max_titles: int | None = None
    with_episodes: bool = True
    pause: float = DEFAULT_PAUSE
    workers: int = DEFAULT_WORKERS
    time_budget_minutes: float = DEFAULT_TIME_BUDGET_MINUTES
    recheck_arabic: bool = False


def load_settings(
    *,
    mode: str = "backfill",
    max_titles: int | None = None,
    with_episodes: bool = True,
    pause: float | None = None,
    workers: int | None = None,
    time_budget_minutes: float | None = None,
    recheck_arabic: bool = False,
    root: Path | None = None,
) -> Settings:
    base = (root or repo_root()).resolve()
    return Settings(
        root=base,
        data_dir=base / "data",
        docs_data_dir=base / "docs" / "data",
        mode=mode,
        max_titles=max_titles,
        with_episodes=with_episodes,
        pause=DEFAULT_PAUSE if pause is None else pause,
        workers=DEFAULT_WORKERS if workers is None else max(1, int(workers)),
        time_budget_minutes=(
            DEFAULT_TIME_BUDGET_MINUTES
            if time_budget_minutes is None
            else max(0.0, float(time_budget_minutes))
        ),
        recheck_arabic=bool(recheck_arabic),
    )
