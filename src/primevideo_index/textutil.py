from __future__ import annotations

import re
import unicodedata
from typing import Any

ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF]")
ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
ARABIC_TATWEEL = "\u0640"
NON_ALNUM = re.compile(r"[^\w\s]+", re.UNICODE)
SPACES = re.compile(r"\s+")
YEAR_RE = re.compile(r"(19|20)\d{2}")
DETAIL_ID_RE = re.compile(r"/detail/([A-Za-z0-9]+)(?:/|$|\?)")
GTI_RE = re.compile(r"amzn1\.dv\.gti\.[0-9a-fA-F-]+")


def has_arabic(value: Any) -> bool:
    return bool(value) and bool(ARABIC_SCRIPT.search(str(value)))


def arabic_or_none(value: Any) -> str | None:
    text = clean_text(value)
    return text if has_arabic(text) else None


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    return SPACES.sub(" ", text).strip()


_QUOTE_PAIRS = {
    '"': '"',
    "'": "'",
    "“": "”",
    "‘": "’",
    "«": "»",
}


def strip_wrapping_quotes(value: Any) -> str:
    text = clean_text(value)
    if len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
        return text[1:-1].strip()
    return text


def clean_person_name(value: Any) -> str:
    text = clean_text(value)
    if text.lower().endswith(" null"):
        text = text[: -len(" null")].strip()
    if text.lower() == "null":
        return ""
    return text


def year_from_date(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, int) and 1800 <= value <= 2100:
        return value
    text = str(value)
    match = YEAR_RE.search(text)
    if not match:
        return None
    year = int(match.group(0))
    if 1800 <= year <= 2100:
        return year
    return None


def extract_detail_id(url: str | None) -> str | None:
    if not url:
        return None
    match = DETAIL_ID_RE.search(url)
    return match.group(1) if match else None


def normalize_title(value: str | None) -> str:
    text = clean_text(value).lower()
    text = unicodedata.normalize("NFKC", text)
    text = ARABIC_DIACRITICS.sub("", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    text = NON_ALNUM.sub(" ", text)
    return SPACES.sub(" ", text).strip()


def normalize_search_text(value: str | None) -> str:
    """Looser Arabic/Latin folding for catalog search."""
    text = clean_text(value).lower()
    text = unicodedata.normalize("NFKC", text)
    text = ARABIC_DIACRITICS.sub("", text)
    text = text.replace(ARABIC_TATWEEL, "")
    replacements = {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ة": "ه",
        "ى": "ي",
        "ؤ": "و",
        "ئ": "ي",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return SPACES.sub(" ", text).strip()


def titles_similar(left: str | None, right: str | None) -> bool:
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if a in b or b in a:
        shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
        return len(shorter) >= 4 and len(shorter) / max(len(longer), 1) >= 0.72
    return False


def primevideo_detail_url(title_id: str, *, language: str = "ar") -> str:
    compact = str(title_id).strip()
    if language == "ar":
        return f"https://www.primevideo.com/-/ar/detail/{compact}"
    return f"https://www.primevideo.com/detail/{compact}"


def listing_url(path: str, *, language: str = "ar") -> str:
    clean = path if path.startswith("/") else f"/{path}"
    if language == "ar":
        if not clean.startswith("/-/ar"):
            clean = f"/-/ar{clean}"
        return f"https://www.primevideo.com{clean}?language=ar_AE"
    return f"https://www.primevideo.com{clean}?language=en_US"
