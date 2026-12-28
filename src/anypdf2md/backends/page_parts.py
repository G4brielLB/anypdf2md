"""Puts together a document that was read in parts, only when no page can be lost or moved."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from itertools import groupby
from typing import NamedTuple

from anypdf2md.page_markers import marked_page, split_marked_pages


class PagePart(NamedTuple):
    """The Markdown of some pages, which were read together.

    `shared` has the pages that start inside a paragraph of an earlier page, which is the value.
    """

    pages: Sequence[int]
    markdown: str
    shared: Mapping[int, int] = {}


def separable_pages(pages: Iterable[int], shared: Mapping[int, int]) -> list[int]:
    """Return the pages that can be cut from the rest of their part without dividing a paragraph.

    A page that shares a paragraph with one that stays out must stay out too, and so must the
    pages of a paragraph that jumps over it.
    """
    kept = set(pages)
    groups = [set(range(first, page + 1)) for page, first in shared.items()]
    while torn := {page for group in groups if not group <= kept for page in group & kept}:
        kept -= torn
    return sorted(kept)


def only_pages(markdown: str, pages: Iterable[int]) -> str:
    """Keep these pages of the Markdown, and any text without a page, which is never lost."""
    kept = {None, *pages}
    texts = [text for text in split_marked_pages(markdown) if marked_page(text) in kept]
    return "\n\n".join(text.strip() for text in texts)


def format_pages(pages: Sequence[int]) -> str:
    """Write pages in the format of `mineru-kit --pages`, such as `1-3,7`."""
    runs: list[list[int]] = []
    for page in sorted(pages):
        if runs and page == runs[-1][1] + 1:
            runs[-1][1] = page
        else:
            runs.append([page, page])
    return ",".join(str(start) if start == end else f"{start}-{end}" for start, end in runs)


def in_page_order(
    parts: Sequence[PagePart], page_count: int, is_blank: Callable[[int], bool]
) -> list[str] | None:
    """Interleave the pages of all parts, or return nothing when any page may be out of place.

    Every page must be in exactly one part, and must have a marker there, unless it is blank or
    its text follows the page before it in the same part. No paragraph may jump over a page of
    another part.
    """
    if sorted(page for part in parts for page in part.pages) != list(range(1, page_count + 1)):
        return None
    pages: list[tuple[int, int, str]] = []
    for index, part in enumerate(parts):
        if any(
            not set(range(first, page)) <= set(part.pages) for page, first in part.shared.items()
        ):
            return None
        marked: set[int] = set()
        for text in split_marked_pages(part.markdown):
            number = marked_page(text)
            if number is None or number not in part.pages:
                return None
            marked.add(number)
            pages.append((number, index, text))
        if any(
            not _has_place(page, part.pages, marked) and not is_blank(page) for page in part.pages
        ):
            return None
    pages.sort(key=lambda page: page[:2])
    # MinerU already joined the paragraphs between pages of the same part
    return [
        "\n\n".join(text.strip() for _, _, text in group)
        for _, group in groupby(pages, key=lambda page: page[1])
    ]


def _has_place(page: int, pages: Sequence[int], marked: set[int]) -> bool:
    while page in pages:
        if page in marked:
            return True
        page -= 1
    return False
