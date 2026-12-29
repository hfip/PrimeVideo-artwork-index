from primevideo_index.artwork import merge_artwork, normalize_image_url


def test_normalize_keeps_published_amazon_urls():
    logo = "https://m.media-amazon.com/images/S/pv-target-images/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.png"
    poster = (
        "https://m.media-amazon.com/images/S/pv-target-images/"
        "9b3cccbc5f4bfb0d75eae235628b9e5e6cece81401506996ba39921363b24404"
        "._UR2000,3000_CLs%7C2000,3000%7C/G/bundle/overlay.jpg"
    )
    assert normalize_image_url(logo) == logo
    assert normalize_image_url(poster) == poster


def test_merge_artwork_keeps_language_logo_variants():
    art = merge_artwork(
        listing_ar={"poster": "https://example.test/poster-ar.jpg"},
        listing_en={"poster": "https://example.test/poster-en.jpg"},
        detail_ar={"logo": None, "backdrop": "https://example.test/back-ar.jpg"},
        detail_en={"logo": "https://example.test/logo-en.png", "backdrop": "https://example.test/back-en.jpg"},
    )
    assert art["poster"] == "https://example.test/poster-ar.jpg"
    assert art["logo"] == "https://example.test/logo-en.png"
    assert art["logo_en"] == "https://example.test/logo-en.png"
    assert art["has_logo"] is True
    assert art["poster_ar"] is None
    assert art["poster_en"] == "https://example.test/poster-en.jpg"
