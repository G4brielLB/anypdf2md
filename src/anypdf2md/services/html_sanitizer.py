"""Allowlist sanitizer for HTML derived from untrusted PDF content."""

from __future__ import annotations

import re

import nh3

_ATTRIBUTES: dict[str, set[str]] = {
    **{tag: set(attrs) for tag, attrs in nh3.ALLOWED_ATTRIBUTES.items()},
    "div": {"class"},
    "span": {"class"},
}
_URL_SCHEMES = {"http", "https", "mailto", "data"}
_RASTER_DATA_URI_RE = re.compile(r"data:image/(?:png|jpe?g|gif|webp);base64,", re.IGNORECASE)
_RELATIVE_PATH_RE = re.compile(r"[^/\\:\s\x00-\x1f][^\\:\x00-\x1f]*")
# Browsers ignore leading control characters, and on Windows "//host" may be a network share
_NETWORK_PATH_RE = re.compile(r"[\x00-\x20]*[/\\]\s*[/\\]")


def _filter_attribute(tag: str, attribute: str, value: str) -> str | None:
    if tag == "img" and attribute == "src":
        # Remote images would contact third parties as soon as the file is opened
        is_local = _RELATIVE_PATH_RE.fullmatch(value) or _RASTER_DATA_URI_RE.match(value)
        return value if is_local else None
    if _NETWORK_PATH_RE.match(value) or value.strip().lower().startswith("data:"):
        return None
    return value


def sanitize_article_html(html: str) -> str:
    """Drop scripts, event handlers, unsafe URLs, and remote images; keep tables and math."""
    return nh3.clean(
        html,
        attributes=_ATTRIBUTES,
        attribute_filter=_filter_attribute,
        url_schemes=_URL_SCHEMES,
    )
