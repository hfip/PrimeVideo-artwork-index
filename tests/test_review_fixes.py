from primevideo_index.pipeline import title_has_gap
from primevideo_index.state import compact_state
from primevideo_index.textutil import strip_wrapping_quotes
from primevideo_index.watchdog import latest_successful_updated_at


def test_strip_wrapping_quotes_from_titles():
    assert strip_wrapping_quotes('"جاك ريتشر"') == "جاك ريتشر"
    assert strip_wrapping_quotes("plain") == "plain"


def test_missing_logo_is_not_a_critical_gap():
    title = {
        "type": "MOVIE",
        "title_ar": "عنوان",
        "artwork": {"poster": "https://example.test/poster.jpg", "logo": None},
    }
    assert title_has_gap(title) is False


def test_compact_state_drops_discovered_cache():
    compacted = compact_state({"_discovered": {"x": 1}, "pending_index_ids": []})
    assert "_discovered" not in compacted


def test_watchdog_uses_newest_successful_run():
    latest = latest_successful_updated_at(
        [{"updatedAt": "2026-12-28T00:00:00Z"}, {"updatedAt": "2026-12-29T12:00:00Z"}]
    )
    assert latest == "2026-12-29T12:00:00Z"
