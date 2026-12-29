from primevideo_index.feed import collect_feed_entries, render_atom_feed


def test_feed_includes_new_title():
    titles = [
        {
            "id": "0M1QP2ZSCW1HZOHASFENK2P9ZM",
            "title_ar": "حقيقة",
            "title_en": "Verity",
            "primevideo_url": "https://www.primevideo.com/-/ar/detail/0M1QP2ZSCW1HZOHASFENK2P9ZM",
            "first_seen": "2026-12-29T00:00:00Z",
            "artwork": {"poster": "https://example.test/poster.jpg"},
            "seasons": [],
        }
    ]
    recent = [
        {
            "id": "0M1QP2ZSCW1HZOHASFENK2P9ZM",
            "kind": "title",
            "detected_at": "2026-12-29T00:00:00Z",
        }
    ]
    entries = collect_feed_entries(titles, recent)
    assert entries
    xml = render_atom_feed(entries, updated="2026-12-29T00:00:00Z")
    assert "Prime Video Artwork Index updates" in xml
    assert "حقيقة" in xml
