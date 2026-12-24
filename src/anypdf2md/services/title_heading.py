"""Avoids printing the title twice: once by the template and once by the converted text."""

from __future__ import annotations

import re

from anypdf2md.text_patterns import HEADING_RE


def without_title_heading(markdown: str, title: str) -> str:
    """Remove the first heading when it only repeats the title and nothing important precedes it."""
    match = HEADING_RE.search(markdown)
    if match is None or _plain(match.group(2)) != _plain(title):
        return markdown
    before = re.sub(r"<!--.*?-->|!\[[^\]]*\]\([^)]*\)", "", markdown[: match.start()])
    if before.strip():
        return markdown
    return markdown[: match.start()] + markdown[match.end() :].lstrip("\n")


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()
