from __future__ import annotations

import json
import re
from typing import Any

HYDRATION_RE = re.compile(
    r'<script[^>]*id="dv-web-page-hydration-data"[^>]*>(.*?)</script>',
    re.S,
)
HTML_TAG_RE = re.compile(r"<html[^>]*>", re.I)


class HydrationError(ValueError):
    """Raised when a Prime Video HTML page has no usable hydration payload."""


def html_attrs(html: str) -> dict[str, str]:
    match = HTML_TAG_RE.search(html or "")
    if not match:
        return {}
    tag = match.group(0)
    attrs: dict[str, str] = {}
    lang = re.search(r'\blang="([^"]+)"', tag, re.I)
    direction = re.search(r'\bdir="([^"]+)"', tag, re.I)
    if lang:
        attrs["lang"] = lang.group(1)
    if direction:
        attrs["dir"] = direction.group(1)
    return attrs


def extract_hydration(html: str) -> dict[str, Any]:
    match = HYDRATION_RE.search(html or "")
    if not match:
        raise HydrationError("Missing dv-web-page-hydration-data payload")
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise HydrationError(f"Invalid hydration JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise HydrationError("Hydration payload must be an object")
    return payload


def page_body(payload: dict[str, Any]) -> dict[str, Any]:
    init = payload.get("init") if isinstance(payload.get("init"), dict) else {}
    preparations = init.get("preparations") if isinstance(init.get("preparations"), dict) else {}
    body = preparations.get("body") if isinstance(preparations.get("body"), dict) else {}
    return body


def listing_body(payload: dict[str, Any]) -> dict[str, Any]:
    return page_body(payload)


def detail_states(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    body = page_body(payload)
    atf = body.get("atf") if isinstance(body.get("atf"), dict) else {}
    btf = body.get("btf") if isinstance(body.get("btf"), dict) else {}
    atf_state = atf.get("state") if isinstance(atf.get("state"), dict) else {}
    btf_state = btf.get("state") if isinstance(btf.get("state"), dict) else {}
    return atf_state, btf_state
