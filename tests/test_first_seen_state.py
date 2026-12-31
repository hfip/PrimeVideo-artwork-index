import json
from pathlib import Path

from primevideo_index.state import compact_state, empty_state, rebuild_first_seen, save_state
from primevideo_index.store import export_outputs


def test_save_state_keeps_first_seen_on_disk_and_in_memory(tmp_path: Path):
    state = empty_state()
    state["first_seen"] = {"0AAA": "2026-12-29T00:00:00Z"}
    compacted = compact_state(state)
    assert compacted["first_seen"] is not state["first_seen"]
    path = tmp_path / "state.json"
    save_state(path, state)
    assert state["first_seen"] == {"0AAA": "2026-12-29T00:00:00Z"}
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["first_seen"] == {"0AAA": "2026-12-29T00:00:00Z"}
    save_state(path, state)
    saved_again = json.loads(path.read_text(encoding="utf-8"))
    assert saved_again["first_seen"] == {"0AAA": "2026-12-29T00:00:00Z"}


def test_rebuild_first_seen_restores_history_from_title_records():
    state = empty_state()
    titles = [
        {"id": "0AAA", "first_seen": "2026-12-28T00:00:00Z"},
        {"id": "0BBB", "first_seen": "2026-12-30T00:00:00Z"},
    ]
    restored = rebuild_first_seen(state, titles)
    assert restored == {
        "0AAA": "2026-12-28T00:00:00Z",
        "0BBB": "2026-12-30T00:00:00Z",
    }
    state["first_seen"]["0AAA"] = "2026-12-27T00:00:00Z"
    rebuild_first_seen(state, titles)
    assert state["first_seen"]["0AAA"] == "2026-12-27T00:00:00Z"
    assert titles[0]["first_seen"] == "2026-12-27T00:00:00Z"


def test_export_rebuilds_empty_first_seen_from_titles(tmp_path: Path):
    root = tmp_path
    (root / "schema").mkdir()
    data_dir = root / "data"
    docs_data = root / "docs" / "data"
    state = empty_state()
    title = {
        "id": "0M1QP2ZSCW1HZOHASFENK2P9ZM",
        "type": "MOVIE",
        "title_ar": "عنوان",
        "title_en": "Title",
        "first_seen": "2026-12-29T00:00:00Z",
        "last_seen": "2026-12-29T00:00:00Z",
        "available": True,
        "seasons": [],
        "artwork": {},
    }
    export_outputs(
        data_dir=data_dir,
        docs_data_dir=docs_data,
        root=root,
        titles=[title],
        state=state,
    )
    saved = json.loads((data_dir / "state.json").read_text(encoding="utf-8"))
    assert saved["first_seen"]["0M1QP2ZSCW1HZOHASFENK2P9ZM"] == "2026-12-29T00:00:00Z"
