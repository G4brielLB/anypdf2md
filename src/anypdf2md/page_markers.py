"""Page markers: `<!-- page: 3 -->` on its own line, before the first block of page 3.

Backends that know the exact page of their output insert them. Page alignment then turns them into
per-page content, and they return to the final Markdown so readers and agents can cite pages.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise
from typing import NamedTuple

_MAX_DIGITS = 9
_MARKER_RE = re.compile(r"^<!-- page: (\d+) -->$", re.MULTILINE)
# What may sit between the two halves of a paragraph: markers, figures, tables, and their captions
_FLOAT_RE = re.compile(
    r"<!--|!\[|\||<table|<small|\W*(?:table|figure|fig\.|tabela|figura)\s", re.IGNORECASE
)
# A plain paragraph that stops at a word or comma; not a heading, formula, code, or list
_UNFINISHED_RE = re.compile(r"(?![#<!$>`\d]|[-*+] )[^\n]*[^\W_],?\Z")
_CONTINUATION_RE = re.compile(r"[a-zß-öø-ÿ][^\n]*\Z")


class PageText(NamedTuple):
    number: int
    text: str


def page_marker(page_number: int) -> str:
    return f"<!-- page: {page_number} -->"


def insert_page_markers(markdown: str, page_starts: Mapping[int, int]) -> str:
    """Insert a marker at each offset, given as `{page_number: offset}`."""
    result = markdown
    for page_number, offset in sorted(page_starts.items(), key=lambda kv: kv[1], reverse=True):
        result = f"{result[:offset]}{page_marker(page_number)}\n\n{result[offset:]}"
    return result


def split_page_markers(
    markdown: str, page_count: int | None = None
) -> tuple[str, dict[int, str], dict[int, int]]:
    """Return the Markdown without markers, the text of each page, and where each page starts."""
    marked = _marked_texts(markdown, page_count)
    if not marked:
        return _escape_markers(markdown), {}, {}

    clean = ""
    pages: dict[int, str] = {}
    starts: dict[int, int] = {}
    for number, text in marked:
        if not text:
            continue
        clean += "\n\n" if clean else ""
        starts.setdefault(number, len(clean))
        clean += text
        pages[number] = f"{pages[number]}\n\n{text}" if number in pages else text
    return clean, pages, starts


def false_marker_pages(markdown: str, page_count: int | None = None) -> list[int]:
    """Return the pages where the PDF itself prints something that looks like a marker."""
    return [
        number
        for number, text in _marked_texts(markdown, page_count, escape=False)
        if _MARKER_RE.search(text)
    ]


def empty_marked_pages(markdown: str) -> set[int]:
    """Return the pages that have a marker but no text after it."""
    return {number for number, text in _marked_texts(markdown, None) if not text}


def read_marked_pages(markdown: str, page_count: int) -> list[PageText]:
    """Return the text of each page of a finished note, without what is before the first one."""
    pages = _marked_texts(markdown, page_count, before_first=False)
    return [PageText(number, text) for number, text in pages if text]


def _marked_texts(
    markdown: str, page_count: int | None, *, before_first: bool = True, escape: bool = True
) -> list[tuple[int, str]]:
    """Return each page with a real marker, and its text."""
    markers = _real_markers(list(_MARKER_RE.finditer(markdown)), page_count)
    if not markers:
        return []
    ends = [*(match.start() for match in markers[1:]), len(markdown)]
    texts = [
        (int(match[1]), markdown[match.end() : end].strip())
        for match, end in zip(markers, ends, strict=True)
    ]
    before = markdown[: markers[0].start()].strip()
    if before and before_first:
        # Content before the first marker belongs to the page before it
        texts.insert(0, (max(texts[0][0] - 1, 1), before))
    return [(number, _escape_markers(text) if escape else text) for number, text in texts]


def _real_markers(matches: Sequence[re.Match[str]], page_count: int | None) -> list[re.Match[str]]:
    """Choose the longest series of growing page numbers.

    A PDF can print something that looks like a marker. Such a line usually repeats, skips, or goes
    back, so the longest series leaves it out.
    """
    tails: list[int] = []  # Smallest number that ends a series of each length
    ends: list[int] = []  # And the position of its marker
    before: list[int | None] = []
    for index, match in enumerate(matches):
        number = int(match[1]) if len(match[1]) < _MAX_DIGITS else 0
        before.append(None)
        if number < 1 or (page_count is not None and number > page_count):
            continue
        place = bisect_left(tails, number)
        before[index] = ends[place - 1] if place else None
        tails[place : place + 1] = [number]
        ends[place : place + 1] = [index]
    chosen: list[re.Match[str]] = []
    current = ends[-1] if ends else None
    while current is not None:
        chosen.append(matches[current])
        current = before[current]
    return chosen[::-1]


def _escape_markers(text: str) -> str:
    """Show a marker that the PDF printed, instead of letting it hide or change page numbers."""
    return _MARKER_RE.sub(r"&lt;!-- page: \1 --&gt;", text)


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
