"""Page markers: `<!-- page: 3 -->` on its own line, before the first block of page 3.

Backends that know the exact page of their output insert them. Page alignment then turns them into
per-page content, and they return to the final Markdown so readers and agents can cite pages.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

_MARKER_RE = re.compile(r"^<!-- page: (\d+) -->$", re.MULTILINE)


def page_marker(page_number: int) -> str:
    return f"<!-- page: {page_number} -->"


def insert_page_markers(markdown: str, page_starts: Mapping[int, int]) -> str:
    """Insert a marker at each offset, given as `{page_number: offset}`."""
    result = markdown
    for page_number, offset in sorted(page_starts.items(), key=lambda kv: kv[1], reverse=True):
        result = f"{result[:offset]}{page_marker(page_number)}\n\n{result[offset:]}"
    return result


def split_page_markers(markdown: str) -> tuple[str, dict[int, str], dict[int, int]]:
    """Return the Markdown without markers, the text of each page, and where each page starts."""
    parts = _MARKER_RE.split(markdown)
    if len(parts) == 1:
        return markdown, {}, {}

    numbered = [(int(parts[i]), parts[i + 1].strip()) for i in range(1, len(parts), 2)]
    if parts[0].strip():
        # Content before the first marker belongs to the page before it
        numbered.insert(0, (max(numbered[0][0] - 1, 1), parts[0].strip()))

    clean = ""
    pages: dict[int, str] = {}
    starts: dict[int, int] = {}
    for number, text in numbered:
        if not text:
            continue
        clean += "\n\n" if clean else ""
        starts.setdefault(number, len(clean))
        clean += text
        pages[number] = f"{pages[number]}\n\n{text}" if number in pages else text
    return clean, pages, starts
