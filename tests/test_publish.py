from primevideo_index.publish import merge_state, newest_wins, reinstall_editable
from primevideo_index.state import empty_state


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


def _full_state(**overrides):
    state = empty_state()
    state.update(overrides)
    return state


def test_merge_state_covers_every_state_field():
    main_state = _full_state(
        version=1,
        updated_at="2026-12-30T01:00:00Z",
        fingerprint="main-fingerprint",
        discovery_complete=False,
        observed_region="NA",
        observed_rating_country="US",
        listing_ids=["main-listing", "shared-listing"],
        pending_index_ids=["main-pending"],
        resolved_ids={"main-pending": "main-pending", "shared": "main-shared"},
        titles={"main-pending": {"id": "main-pending", "title": "Main", "indexed": True}},
        unavailable_ids=["gone-main"],
        unavailable_reasons={"gone-main": "listing"},
        first_seen={"shared": "2026-12-29T00:00:00Z", "main-only": "2026-12-28T00:00:00Z"},
        recent=[
            {
                "id": "main-pending",
                "kind": "title",
                "detected_at": "2026-12-30T01:00:00Z",
                "message_ar": "قديم",
            }
        ],
        gap_attempts={"shared": "2026-12-29T00:00:00Z", "main-gap": "2026-12-28T00:00:00Z"},
        unavailable_attempts={"gone-main": "2026-12-28T00:00:00Z"},
        listing_artwork={"shared-listing": {"poster": "https://example.test/main.jpg", "title_ar": "قديم"}},
        pending_listing_urls=["https://example.test/main-browse"],
        visited_listing_urls=["aaa", "bbb"],
        listing_discovery_complete=False,
        bfs_rounds=[{"indexed": 1, "pending_after": 4}],
        last_round_new_ids=2,
        listing_pages_since_new=3,
        listing_saturated=False,
        seed_source={"url": "https://example.test/main-seeds"},
        seed_results={"updated_at": "2026-12-29T00:00:00Z", "copied_titles": 1},
        seed_ids=["seed-main"],
        extra_future_key="keep-me",
    )
    run_state = _full_state(
        version=1,
        updated_at="2026-12-30T03:00:00Z",
        fingerprint="run-fingerprint",
        discovery_complete=False,
        observed_region="SA",
        observed_rating_country="SA",
        listing_ids=["run-listing", "shared-listing"],
        pending_index_ids=["run-pending", "main-pending"],
        resolved_ids={"run-pending": "run-pending", "shared": "run-shared"},
        titles={"run-pending": {"id": "run-pending", "title": "Run", "indexed": True}},
        unavailable_ids=["gone-run"],
        unavailable_reasons={"gone-run": "fetch"},
        first_seen={"shared": "2026-12-30T00:00:00Z", "run-only": "2026-12-30T02:00:00Z"},
        recent=[
            {
                "id": "run-pending",
                "kind": "title",
                "detected_at": "2026-12-30T03:00:00Z",
                "message_ar": "جديد",
            },
            {
                "id": "main-pending",
                "kind": "title",
                "detected_at": "2026-12-30T01:00:00Z",
                "message_ar": "قديم",
            },
        ],
        gap_attempts={"shared": "2026-12-30T02:00:00Z", "run-gap": "2026-12-30T02:30:00Z"},
        unavailable_attempts={"gone-run": "2026-12-30T02:00:00Z", "gone-main": "2026-12-30T01:30:00Z"},
        listing_artwork={
            "shared-listing": {"logo": "https://example.test/run.png", "title_en": "Shared"},
            "run-listing": {"poster": "https://example.test/run.jpg"},
        },
        pending_listing_urls=["https://example.test/run-browse"],
        visited_listing_urls=["bbb", "ccc", "ddd"],
        listing_discovery_complete=True,
        bfs_rounds=[{"indexed": 2, "pending_after": 3}],
        last_round_new_ids=5,
        listing_pages_since_new=0,
        listing_saturated=True,
        seed_source={"imported_at": "2026-12-30T02:00:00Z"},
        seed_results={"updated_at": "2026-12-30T02:00:00Z", "copied_titles": 9},
        seed_ids=["seed-run"],
    )

    merged = merge_state(main_state, run_state)
    expected_keys = set(empty_state()) | {"extra_future_key"}
    assert expected_keys <= set(merged)

    assert merged["version"] == 1
    assert merged["updated_at"] == "2026-12-30T03:00:00Z"
    assert merged["fingerprint"] == "run-fingerprint"
    assert merged["observed_region"] == "SA"
    assert merged["observed_rating_country"] == "SA"
    assert merged["listing_ids"] == ["main-listing", "run-listing", "shared-listing"]
    assert merged["pending_index_ids"] == ["run-pending", "main-pending"]
    assert merged["resolved_ids"]["shared"] == "run-shared"
    assert merged["resolved_ids"]["main-pending"] == "main-pending"
    assert merged["titles"]["main-pending"]["title"] == "Main"
    assert merged["titles"]["run-pending"]["title"] == "Run"
    assert merged["unavailable_ids"] == ["gone-main", "gone-run"]
    assert merged["unavailable_reasons"]["gone-main"] == "listing"
    assert merged["unavailable_reasons"]["gone-run"] == "fetch"
    assert merged["first_seen"]["shared"] == "2026-12-29T00:00:00Z"
    assert merged["first_seen"]["main-only"] == "2026-12-28T00:00:00Z"
    assert merged["first_seen"]["run-only"] == "2026-12-30T02:00:00Z"
    assert [item["id"] for item in merged["recent"]] == ["run-pending", "main-pending"]
    assert merged["gap_attempts"]["shared"] == "2026-12-30T02:00:00Z"
    assert merged["gap_attempts"]["main-gap"] == "2026-12-28T00:00:00Z"
    assert merged["gap_attempts"]["run-gap"] == "2026-12-30T02:30:00Z"
    assert merged["unavailable_attempts"]["gone-main"] == "2026-12-30T01:30:00Z"
    assert merged["unavailable_attempts"]["gone-run"] == "2026-12-30T02:00:00Z"
    assert merged["listing_artwork"]["shared-listing"]["poster"] == "https://example.test/main.jpg"
    assert merged["listing_artwork"]["shared-listing"]["logo"] == "https://example.test/run.png"
    assert merged["listing_artwork"]["run-listing"]["poster"] == "https://example.test/run.jpg"
    assert merged["pending_listing_urls"] == [
        "https://example.test/run-browse",
        "https://example.test/main-browse",
    ]
    assert merged["visited_listing_urls"] == ["aaa", "bbb", "ccc", "ddd"]
    assert merged["listing_discovery_complete"] is False
    assert merged["discovery_complete"] is False
    assert merged["bfs_rounds"] == [{"indexed": 1, "pending_after": 4}, {"indexed": 2, "pending_after": 3}]
    assert merged["last_round_new_ids"] == 5
    assert merged["listing_pages_since_new"] == 0
    assert merged["listing_saturated"] is True
    assert merged["seed_source"]["url"] == "https://example.test/main-seeds"
    assert merged["seed_source"]["imported_at"] == "2026-12-30T02:00:00Z"
    assert merged["seed_results"]["copied_titles"] == 9
    assert merged["seed_ids"] == ["seed-main", "seed-run"]
    assert merged["extra_future_key"] == "keep-me"


def test_merge_state_keeps_newest_recent_and_caps_at_250():
    main_recent = [
        {"id": f"main-{index}", "kind": "title", "detected_at": f"2026-12-29T00:00:{index:02d}Z"}
        for index in range(60)
    ] + [
        {"id": f"main-late-{index}", "kind": "title", "detected_at": f"2026-12-29T01:00:{index:02d}Z"}
        for index in range(140)
    ]
    run_recent = [
        {"id": f"run-{index}", "kind": "title", "detected_at": f"2026-12-30T00:00:{index:02d}Z"}
        for index in range(60)
    ]
    merged = merge_state({"recent": main_recent}, {"recent": run_recent})
    assert len(merged["recent"]) == 250
    assert merged["recent"][0]["id"] == "run-59"
    assert merged["recent"][-1]["id"].startswith("main-")


def test_reinstall_editable_installs_setuptools_before_no_build_isolation(monkeypatch, tmp_path):
    calls = []

    def fake_check_call(command, cwd=None):
        calls.append(command)

    monkeypatch.setattr("primevideo_index.publish.subprocess.check_call", fake_check_call)
    reinstall_editable(tmp_path)
    assert calls[0][3:6] == ["install", "setuptools>=68", "wheel"]
    assert "--no-build-isolation" in calls[1]
    assert calls[1][-1] == "."
