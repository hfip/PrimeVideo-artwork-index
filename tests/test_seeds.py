from primevideo_index.seeds import extract_seed_ids, import_seed_ids


def test_extract_seed_ids_keeps_only_public_ids():
    payload = {
        "titles": [
            {
                "id": "0F5PIYIVMRFRAKPMMOQG9U53CG",
                "url": "https://www.primevideo.com/-/ar/detail/0F5PIYIVMRFRAKPMMOQG9U53CG",
                "title_ar": "should-not-be-copied",
                "poster": "https://image.tmdb.org/example.jpg",
            },
            {"url": "https://www.primevideo.com/detail/B0HF4GRKLF"},
            {"id": "amzn1.dv.gti.not-a-public-id"},
        ]
    }
    assert extract_seed_ids(payload) == ["0F5PIYIVMRFRAKPMMOQG9U53CG", "B0HF4GRKLF"]


def test_import_seed_ids_prepends_unseen_ids_only():
    state = {
        "pending_index_ids": ["0EXISTINGPENDING000000001"],
        "resolved_ids": {"0ALREADYRESOLVED00000001": "0ALREADYRESOLVED00000001"},
        "titles": {"0ALREADYINDEXED000000001": {"id": "0ALREADYINDEXED000000001"}},
    }
    result = import_seed_ids(
        state,
        [
            "0ALREADYRESOLVED00000001",
            "0ALREADYINDEXED000000001",
            "0EXISTINGPENDING000000001",
            "0NEWSEEDTITLE00000000001",
        ],
        source_url="https://example.test/index.json",
    )
    assert result["added"] == 1
    assert state["pending_index_ids"][0] == "0NEWSEEDTITLE00000000001"
    assert state["seed_source"]["name"] == "public-id-list"
    assert "poster" not in state["seed_source"]
    assert state["discovery_complete"] is False
