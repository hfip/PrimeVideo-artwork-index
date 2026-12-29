from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

PV_HASH_RE = re.compile(
    r"(https://m\.media-amazon\.com/images/S/pv-target-images/[0-9a-f]{64})",
    re.I,
)


def _image_url(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        url = value.get("url")
        if isinstance(url, str) and url.strip():
            return url.strip()
    return None


def normalize_image_url(url: str | None) -> str | None:
    """Return a direct official image URL without Amazon overlay transforms."""
    raw = _image_url(url)
    if not raw:
        return None
    parts = urlsplit(raw)
    if not parts.scheme or not parts.netloc:
        return None
    # Keep the published Amazon URL, including overlay transforms. Bare hash URLs
    # sometimes return HTTP 403 even when the transformed listing URL loads.
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def artwork_complete(art: dict[str, Any]) -> bool:
    return bool(art.get("poster") and art.get("logo") and art.get("backdrop"))


def _first(*candidates: Any) -> str | None:
    for candidate in candidates:
        url = normalize_image_url(candidate if not isinstance(candidate, dict) else candidate)
        if url:
            return url
        if isinstance(candidate, dict):
            nested = normalize_image_url(candidate)
            if nested:
                return nested
    return None


def extract_detail_images(images: dict[str, Any] | None) -> dict[str, str | None]:
    images = images or {}
    packshot = normalize_image_url(images.get("packshot") or images.get("titleshot"))
    titleshot = normalize_image_url(images.get("titleshot") or images.get("packshot"))
    covershot = normalize_image_url(images.get("covershot"))
    heroshot = normalize_image_url(images.get("heroshot"))
    logo = normalize_image_url(images.get("titleLogo") or images.get("titlelogo"))
    poster = normalize_image_url(images.get("poster2x3")) or packshot
    backdrop = covershot or heroshot
    return {
        "poster": poster,
        "packshot": packshot,
        "titleshot": titleshot,
        "logo": logo,
        "logo_png": logo,
        "backdrop": backdrop,
        "covershot": covershot,
        "heroshot": heroshot,
        "thumbnail": packshot or heroshot,
    }


def extract_listing_images(images: dict[str, Any] | None) -> dict[str, str | None]:
    images = images or {}
    poster = normalize_image_url(images.get("poster2x3") or images.get("cover"))
    logo = normalize_image_url(images.get("titleLogo") or images.get("titlelogo"))
    backdrop = normalize_image_url(images.get("hero") or images.get("cover"))
    return {
        "poster": poster,
        "logo": logo,
        "logo_png": logo,
        "backdrop": backdrop,
    }


def merge_artwork(
    *,
    listing_ar: dict[str, Any] | None = None,
    listing_en: dict[str, Any] | None = None,
    detail_ar: dict[str, Any] | None = None,
    detail_en: dict[str, Any] | None = None,
) -> dict[str, Any]:
    listing_ar = listing_ar or {}
    listing_en = listing_en or {}
    detail_ar = detail_ar or {}
    detail_en = detail_en or {}

    poster_ar = listing_ar.get("poster") or detail_ar.get("poster")
    poster_en = listing_en.get("poster") or detail_en.get("poster")
    logo_ar = detail_ar.get("logo") or listing_ar.get("logo")
    logo_en = detail_en.get("logo") or listing_en.get("logo")
    backdrop_ar = detail_ar.get("backdrop") or listing_ar.get("backdrop")
    backdrop_en = detail_en.get("backdrop") or listing_en.get("backdrop")

    poster = poster_ar or poster_en
    logo = logo_ar or logo_en
    backdrop = backdrop_ar or backdrop_en
    packshot = detail_ar.get("packshot") or detail_en.get("packshot")
    heroshot = detail_ar.get("heroshot") or detail_en.get("heroshot")
    covershot = detail_ar.get("covershot") or detail_en.get("covershot")
    titleshot = detail_ar.get("titleshot") or detail_en.get("titleshot")

    art = {
        "poster": poster,
        "poster_ar": poster_ar if poster_ar and poster_ar != poster_en else poster_ar,
        "poster_en": poster_en,
        "logo": logo,
        "logo_ar": logo_ar,
        "logo_en": logo_en,
        "logo_png": logo,
        "backdrop": backdrop,
        "backdrop_ar": backdrop_ar,
        "backdrop_en": backdrop_en,
        "packshot": packshot,
        "titleshot": titleshot,
        "covershot": covershot,
        "heroshot": heroshot,
        "thumbnail": packshot or heroshot or poster,
        "has_poster": bool(poster),
        "has_logo": bool(logo),
        "has_backdrop": bool(backdrop),
    }
    # Keep language variants only when they differ from the primary URL.
    if art["poster_ar"] == art["poster"]:
        art["poster_ar"] = art["poster_ar"]
    if art["logo_ar"] and art["logo_en"] and art["logo_ar"] == art["logo_en"]:
        art["logo_ar"] = art["logo_ar"]
    return art
