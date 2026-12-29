from __future__ import annotations

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from primevideo_index.config import BASE_URL, ROBOTS_URL, USER_AGENT


class RobotsPolicy:
    """Honor Prime Video robots.txt before requesting public HTML pages."""

    def __init__(self, parser: RobotFileParser | None = None):
        self.parser = parser or RobotFileParser()
        self.loaded = parser is not None

    @classmethod
    def from_text(cls, text: str, url: str = ROBOTS_URL) -> "RobotsPolicy":
        parser = RobotFileParser()
        parser.set_url(url)
        parser.parse(text.splitlines())
        policy = cls(parser)
        policy.loaded = True
        return policy

    def allowed(self, url: str, user_agent: str = USER_AGENT) -> bool:
        if not self.loaded:
            return True
        parsed = urlparse(url)
        if parsed.netloc and parsed.netloc not in {"www.primevideo.com", "primevideo.com"}:
            return True
        path = parsed.path or "/"
        # Extra hard blocks even if a future robots.txt is incomplete.
        lowered = path.lower()
        if "/api" in lowered or "/search" in lowered or "/hp/video/" in lowered:
            return False
        return bool(self.parser.can_fetch(user_agent, url if parsed.scheme else f"{BASE_URL}{path}"))
