import json
from pathlib import Path

from primevideo_index.config import load_settings
from primevideo_index.merge_records import merge_title_record, newest_wins
from primevideo_index.pipeline import Indexer
from primevideo_index.state import empty_state, save_state


def test_older_shard_record_does_not_replace_newer_restored_title():
    restored = {
        "id": "0TITLE",
        "title_en": "Newer release title",
        "last_seen": "2026-12-31T03:55:28Z",
        "first_seen": "2026-12-31T03:55:28Z",
        "artwork": {"poster": "https://example.test/new.jpg"},
        "seasons": [
            {
                "id": "0SEASON",
                "episode_count": 1,
                "episodes": [{"id": "0EP1", "title_en": "New episode", "first_seen": "2026-12-31T03:55:28Z"}],
            }
        ],
        "listing_ids": ["B0NEW"],
    }
    shard = {
        "id": "0TITLE",
        "title_en": "Older shard title",
        "last_seen": "2026-12-31T01:17:02Z",
        "first_seen": "2026-12-30T23:22:44Z",
        "artwork": {"poster": "https://example.test/old.jpg", "logo": "https://example.test/logo.png"},
        "seasons": [
            {
                "id": "0SEASON",
                "episode_count": 2,
                "episodes": [
                    {"id": "0EP1", "title_en": "Old episode", "first_seen": "2026-12-30T23:22:44Z"},
                    {"id": "0EP2", "title_en": "Only in shard", "first_seen": "2026-12-30T23:30:00Z"},
                ],
            }
        ],
        "listing_ids": ["B0OLD"],
    }

    merged = merge_title_record(restored, shard)

    assert merged["title_en"] == "Newer release title"
    assert merged["last_seen"] == "2026-12-31T03:55:28Z"
    assert merged["first_seen"] == "2026-12-30T23:22:44Z"
    assert merged["artwork"]["poster"] == "https://example.test/new.jpg"
    assert merged["artwork"]["logo"] == "https://example.test/logo.png"
    episode_ids = {episode["id"] for episode in merged["seasons"][0]["episodes"]}
    assert episode_ids == {"0EP1", "0EP2"}
    assert merged["listing_ids"] == ["B0NEW", "B0OLD"]


def test_newer_incoming_record_wins_and_publish_merge_uses_the_same_rule():
    older = {"id": "0TITLE", "title_en": "Old", "last_seen": "2026-12-31T01:00:00Z", "first_seen": "2026-12-30T00:00:00Z"}
    newer = {"id": "0TITLE", "title_en": "New", "last_seen": "2026-12-31T04:00:00Z", "first_seen": "2026-12-31T04:00:00Z"}
    merged = newest_wins({"0TITLE": older}, {"0TITLE": newer})
    assert merged["0TITLE"]["title_en"] == "New"
    assert merged["0TITLE"]["first_seen"] == "2026-12-30T00:00:00Z"


def test_merge_shards_keeps_newer_restored_title(tmp_path: Path):
    data = tmp_path / "data"
    titles = data / "titles"
    titles.mkdir(parents=True)
    state = empty_state()
    save_state(data / "state.json", state)
    (titles / "0TITLE.json").write_text(
        json.dumps(
            {
                "id": "0TITLE",
                "type": "MOVIE",
                "title_en": "Restored newer",
                "last_seen": "2026-12-31T03:55:28Z",
                "first_seen": "2026-12-30T12:00:00Z",
                "artwork": {"poster": "https://example.test/restored.jpg"},
            }
        ),
        encoding="utf-8",
    )
    shard = tmp_path / "shard-input" / "shard-0-6"
    (shard / "titles").mkdir(parents=True)
    (shard / "titles" / "0TITLE.json").write_text(
        json.dumps(
            {
                "id": "0TITLE",
                "type": "MOVIE",
                "title_en": "Shard older",
                "last_seen": "2026-12-31T01:17:02Z",
                "first_seen": "2026-12-30T23:22:44Z",
                "artwork": {"poster": "https://example.test/shard.jpg"},
            }
        ),
        encoding="utf-8",
    )
    (shard / "shard-result.json").write_text(
        json.dumps({"resolved": {"0TITLE": "0TITLE"}, "failed": {}, "leftover": [], "related_ids": []}),
        encoding="utf-8",
    )

    settings = load_settings(mode="merge-shards", root=tmp_path)
    indexer = Indexer(settings)
    indexer.shard_input = str(tmp_path / "shard-input")
    indexer.merge_shards()

    saved = json.loads((titles / "0TITLE.json").read_text(encoding="utf-8"))
    assert saved["title_en"] == "Restored newer"
    assert saved["last_seen"] == "2026-12-31T03:55:28Z"
    assert saved["first_seen"] == "2026-12-30T12:00:00Z"
