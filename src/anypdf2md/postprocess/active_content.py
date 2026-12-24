"""Makes text that came from a PDF harmless for the programs that open the Markdown."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document

# Possessive quantifiers keep a long run of spaces from taking minutes
_REMOTE = r"\s*+<?+\s*+(?:(?!data:image/)[a-z][a-z0-9+.-]*:|[/\\]{2})"
_REMOTE_IMAGE_RE = re.compile(
    rf"!(?=\[(?:(?!\]\(|\n\n)[\s\S]){{0,2000}}\]\({_REMOTE})", re.IGNORECASE
)
_REMOTE_DEFINITION_RE = re.compile(rf"^( {{0,3}})\[(?=[^\]\n]+\]:{_REMOTE})", re.I | re.M)
_ACTIVE_TAG_RE = re.compile(
    r"<(?=/?(?:script|iframe|object|embed|link|meta|base|form|style|svg|video|audio)\b)", re.I
)
_IMAGE_TAG_RE = re.compile(r"<(?=img\b(?P<attributes>[^<>]*))", re.IGNORECASE)
_LOCAL_IMAGE_RE = re.compile(r"""\ssrc\s*=\s*["']?(?:figures|images)/[^\\:]*$""", re.IGNORECASE)
# Obsidian plugins run these blocks as code
_ACTIVE_FENCE_RE = re.compile(
    r"^([ \t>]*(?:`{3,}|~{3,}))[ \t]*(?:dataview|templater|tasks|button|js-engine|run-)\S*",
    re.IGNORECASE | re.MULTILINE,
)
_INLINE_QUERY_RE = re.compile(r"`(?=\$?=)")
_OWN_MARKER_RE = re.compile(r"<!--\s*anypdf2md:", re.IGNORECASE)


class ActiveContentPostProcessor:
    """Disables remote images, code blocks run by Obsidian plugins, and active HTML tags."""

    name = "active_content"

    def process(self, document: Document) -> Document:
        document.markdown = neutralize(document.markdown)
        return document


def neutralize(markdown: str) -> str:
    text = _REMOTE_IMAGE_RE.sub("", markdown)
    text = _REMOTE_DEFINITION_RE.sub(r"\1\\[", text)
    text = _ACTIVE_TAG_RE.sub("&lt;", text)
    text = _IMAGE_TAG_RE.sub(_escape_remote_tag, text)
    text = _ACTIVE_FENCE_RE.sub(r"\1text", text)
    text = _INLINE_QUERY_RE.sub("` ", text)
    return without_own_markers(text)


def without_own_markers(text: str) -> str:
    """Keep a PDF from imitating the markers that protect the notes of the user."""
    return _OWN_MARKER_RE.sub("<!-- ", text)


def escape_plain_text(text: str) -> str:
    """Escape text that never was Markdown, such as the text layer of a PDF."""
    text = text.replace("<", "&lt;").replace("](", "]\\(").replace("![", "!\\[")
    return re.sub(r"`{3,}|~{3,}", lambda match: "\\" + "\\".join(match.group(0)), text)


def _escape_remote_tag(match: re.Match[str]) -> str:
    return "<" if _LOCAL_IMAGE_RE.search(match.group("attributes")) else "&lt;"
