"""Page markers: `<!-- page: 3 -->` on its own line, before the first block of page 3.

Backends that know the exact page of their output insert them. Page alignment then turns them into
per-page content, and they return to the final Markdown so readers and agents can cite pages.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise

_MARKER_RE = re.compile(r"^<!-- page: (\d+) -->$", re.MULTILINE)
# What may sit between the two halves of a paragraph: markers, figures, tables, and their captions
_FLOAT_RE = re.compile(
    r"<!--|!\[|\||<table|<small|\W*(?:table|figure|fig\.|tabela|figura)\s", re.IGNORECASE
)
# A plain paragraph that stops at a word or comma; not a heading, formula, code, or list
_UNFINISHED_RE = re.compile(r"(?![#<!$>`\d]|[-*+] )[^\n]*[^\W_],?\Z")
_CONTINUATION_RE = re.compile(r"[a-zß-öø-ÿ][^\n]*\Z")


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


def split_marked_pages(markdown: str) -> list[str]:
    """Return the text of each page, still with its marker."""
    offsets = [0, *(match.start() for match in _MARKER_RE.finditer(markdown)), len(markdown)]
    pages = [markdown[start:end] for start, end in pairwise(offsets)]
    return [page for page in pages if page.strip()]


def marked_page(text: str) -> int | None:
    """Return the page of a text that starts with a marker."""
    match = _MARKER_RE.match(text)
    return int(match[1]) if match else None


def join_page_ranges(parts: Iterable[str]) -> str:
    """Join consecutive parts of a document, rebuilding a paragraph divided between two of them."""
    blocks: list[str] = []
    for part in parts:
        following = [block for block in part.strip().split("\n\n") if block]
        end = next(
            (i for i in reversed(range(len(blocks))) if not _FLOAT_RE.match(blocks[i])), None
        )
        start = next((i for i, text in enumerate(following) if not _FLOAT_RE.match(text)), None)
        if (
            end is not None
            and start is not None
            and _UNFINISHED_RE.match(blocks[end])
            and _CONTINUATION_RE.match(following[start])
        ):
            # The paragraph stays on the page where it begins
            blocks[end] = f"{blocks[end]} {following.pop(start)}"
        blocks.extend(following)
    return "\n\n".join(blocks)


def _first_text_block(blocks: Sequence[str], order: Iterable[int]) -> int | None:
    return next((i for i in order if not _FLOAT_RE.match(blocks[i])), None)
