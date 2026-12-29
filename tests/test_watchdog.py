from datetime import datetime, timezone

from primevideo_index.watchdog import evaluate_run_freshness, opened_by_watchdog


def test_fresh_run_is_not_stale():
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    result = evaluate_run_freshness("2026-12-29T00:00:00Z", now=now)
    assert result["stale"] is False
    assert result["has_successful_run"] is True


def test_missing_run_is_stale():
    result = evaluate_run_freshness(None)
    assert result["stale"] is True
    assert result["has_successful_run"] is False


def test_watchdog_marker_detection():
    assert opened_by_watchdog("Index health alert", "<!-- primevideo-index-watchdog -->")
    assert not opened_by_watchdog("Index health alert", "daily failure")
