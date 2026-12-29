import json
from pathlib import Path

from primevideo_index.config import load_settings
from primevideo_index.pipeline import Indexer
from primevideo_index.state import empty_state, save_state


def test_merge_keeps_retryable_ids_in_the_frontier(tmp_path):
    data = tmp_path / "data"
    titles = data / "titles"
    titles.mkdir(parents=True)
    state = empty_state()
    state["pending_index_ids"] = ["0RETRYABLESEED0000000001", "0DONESEED000000000000001"]
    state["listing_discovery_complete"] = True
    save_state(data / "state.json", state)

    shard = tmp_path / "shard-input" / "shard-0-1"
    (shard / "titles").mkdir(parents=True)
    (shard / "titles" / "0DONESEED000000000000001.json").write_text(
        json.dumps(
            {
                "id": "0DONESEED000000000000001",
                "type": "MOVIE",
                "title_ar": "عنوان",
                "title_en": "Title",
                "listing_ids": ["0DONESEED000000000000001"],
                "available": True,
            }
        ),
        encoding="utf-8",
    )
    (shard / "shard-result.json").write_text(
        json.dumps(
            {
                "resolved": {"0DONESEED000000000000001": "0DONESEED000000000000001"},
                "retryable": {"0RETRYABLESEED0000000001": "detail page unavailable"},
                "leftover": ["0RETRYABLESEED0000000001"],
                "related_ids": [],
            }
        ),
        encoding="utf-8",
    )

    settings = load_settings(mode="merge-shards", root=tmp_path)
    indexer = Indexer(settings)
    indexer.shard_input = str(tmp_path / "shard-input")
    result = indexer.merge_shards()
    merged = json.loads((data / "state.json").read_text(encoding="utf-8"))
    assert "0RETRYABLESEED0000000001" in merged["pending_index_ids"]
    assert "0DONESEED000000000000001" not in merged["pending_index_ids"]
    assert result["failed_ids"] == 0
