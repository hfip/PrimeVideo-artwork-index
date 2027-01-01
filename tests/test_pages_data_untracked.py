from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_generated_dashboard_shards_are_ignored():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "docs/data/catalog/" in ignore
    assert "docs/data/titles/" in ignore
    assert "docs/data/browse/" in ignore
