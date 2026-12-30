from primevideo_index.publish import merge_state, newest_wins


def test_newest_title_wins_and_frontier_is_unioned():
    merged = newest_wins(
        {"a": {"id": "a", "last_seen": "2026-12-30T01:00:00Z"}},
        {
            "a": {"id": "a", "last_seen": "2026-12-30T02:00:00Z"},
            "b": {"id": "b", "last_seen": "2026-12-30T00:30:00Z"},
        },
    )
    assert merged["a"]["last_seen"] == "2026-12-30T02:00:00Z"
    assert merged["b"]["id"] == "b"
    state = merge_state(
        {"pending_index_ids": ["main-id"], "resolved_ids": {"main-id": "main-id"}},
        {"pending_index_ids": ["run-id"], "resolved_ids": {"run-id": "run-id"}},
    )
    assert state["pending_index_ids"] == ["run-id", "main-id"]
    assert state["resolved_ids"]["run-id"] == "run-id"
