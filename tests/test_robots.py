from pathlib import Path

from primevideo_index.robots import RobotsPolicy

FIXTURES = Path(__file__).parent / "fixtures"


def test_robots_blocks_api_and_search():
    policy = RobotsPolicy.from_text((FIXTURES / "robots.txt").read_text(encoding="utf-8"))
    assert policy.allowed("https://www.primevideo.com/storefront")
    assert policy.allowed("https://www.primevideo.com/-/ar/detail/B0HF4GRKLF")
    assert not policy.allowed("https://www.primevideo.com/api/foo")
    assert not policy.allowed("https://www.primevideo.com/search")
    assert not policy.allowed("https://www.primevideo.com/region/na/api/foo")
