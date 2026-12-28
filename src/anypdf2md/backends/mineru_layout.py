"""Finds where each MinerU block landed in the Markdown.

MinerU reports the position of every block on the page, but not in the Markdown it writes.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

# Kept out of the Markdown by MinerU
RUNNING_TYPES = frozenset({"header", "footer", "page_number", "aside_text", "page_aside_text"})
BODY_TYPES = frozenset({"text", "doc_title", "paragraph_title"})
_FLOWING_TYPES = BODY_TYPES | {"ref_text"}
_BLOCK_START_RE = re.compile(r"(?:\A|\n\n)(?:#{1,6} )?\Z")

BBox = tuple[float, float, float, float]


@dataclass(slots=True)
class Block:
    """One region of a page. `bbox` is left, top, right, bottom, from 0 to 1."""

    page: int
    kind: str
    bbox: BBox
    texts: tuple[str, ...]
    image: str = ""
    start: int | None = None
    end: int = 0
    opens_paragraph: bool = False

    @property
    def is_running(self) -> bool:
        return self.kind in RUNNING_TYPES


def read_blocks(pages: Sequence[dict[str, Any]]) -> list[Block]:
    """Flatten `structured_content.json` into blocks with one-based page numbers."""
    return [
        Block(
            page=int(page["page_idx"]) + 1,
            kind=str(raw.get("type", "")),
            bbox=_bbox(raw.get("bbox")),
            texts=tuple(_block_texts(raw)),
            image=str(raw.get("image_source") or ""),
        )
        for page in pages
        for raw in page["blocks"]
    ]


def locate_blocks(markdown: str, blocks: Sequence[Block]) -> None:
    """Fill `start` and `end` of each block found in the Markdown.

    Texts that appear once are safe anchors. Repeated ones, such as a title that is also in the
    table of contents, are only searched between the anchors of the pages around them.
    """
    for block in blocks:
        block.start, block.end, block.opens_paragraph = None, 0, False
    body = [block for block in blocks if not block.is_running]
    unique: list[tuple[Block, str, int]] = []
    for block in body:
        for text in block.texts:
            offset = markdown.find(text)
            if offset >= 0 and markdown.find(text, offset + 1) < 0:
                unique.append((block, text, offset))
    anchors = [unique[i] for i in _longest_increasing([offset for _, _, offset in unique])]

    taken: set[int] = set()
    for block in body:
        low = max((o + 1 for b, _, o in anchors if b.page < block.page), default=0)
        high = min((o for b, _, o in anchors if b.page > block.page), default=len(markdown))
        for text in block.texts:
            for offset in _occurrences(markdown, text, low, high):
                if offset in taken:
                    continue
                prefix = _BLOCK_START_RE.search(markdown, max(0, offset - 9), offset)
                if prefix is None and markdown.find(text, offset + 1, high) >= 0:
                    continue  # Ambiguous fragment of some other paragraph
                taken.add(offset)
                _place(block, markdown, offset, len(text), prefix)
                break


def page_starts(blocks: Sequence[Block]) -> dict[int, int]:
    """Return the offset where each page starts.

    A paragraph that continues on the next page is a single block in the Markdown, so it stays on
    the page where it begins.
    """
    starts: dict[int, int] = {}
    previous = -1
    for page in sorted({block.page for block in blocks}):
        offsets = [
            block.start
            for block in blocks
            if block.page == page and block.opens_paragraph and block.start is not None
        ]
        start = min((offset for offset in offsets if offset > previous), default=None)
        if start is not None:
            starts[page] = previous = start
    return starts


def shared_pages(blocks: Sequence[Block]) -> dict[int, int]:
    """Return the pages that cannot be cut from the page before them, which is the value.

    A paragraph goes from one to the other, or the place where the page starts is not known. The
    blocks must be located in the Markdown.
    """
    starts = page_starts(blocks)
    shared: dict[int, int] = {}
    previous: int | None = None
    for page in sorted({block.page for block in blocks if not block.is_running}):
        content = [block for block in blocks if block.page == page and not block.is_running]
        first_text = next((block for block in content if block.kind in _FLOWING_TYPES), content[0])
        opens = all(x.opens_paragraph for x in (content[0], first_text)) and page in starts
        if previous is not None and not opens:
            shared[page] = previous
        previous = page
    return shared


def _place(
    block: Block, markdown: str, offset: int, length: int, prefix: re.Match[str] | None
) -> None:
    paragraph_end = markdown.find("\n\n", offset + length)
    end = paragraph_end if paragraph_end >= 0 else len(markdown)
    if prefix is not None:
        offset -= len(prefix.group(0).lstrip("\n"))
    # An image and its caption are separate pieces of the same block
    block.opens_paragraph = block.opens_paragraph or prefix is not None
    block.start = offset if block.start is None else min(block.start, offset)
    block.end = max(block.end, end)


def _occurrences(markdown: str, text: str, low: int, high: int) -> Iterator[int]:
    offset = markdown.find(text, low, high + len(text))
    while 0 <= offset <= high:
        yield offset
        offset = markdown.find(text, offset + 1, high + len(text))


def _longest_increasing(values: Sequence[int]) -> list[int]:
    """Return the indexes of the longest increasing subsequence."""
    tails: list[int] = []
    tail_indexes: list[int] = []
    previous: list[int] = []
    for index, value in enumerate(values):
        position = bisect_left(tails, value)
        previous.append(tail_indexes[position - 1] if position else -1)
        tails[position : position + 1] = [value]
        tail_indexes[position : position + 1] = [index]
    result: list[int] = []
    index = tail_indexes[-1] if tail_indexes else -1
    while index >= 0:
        result.append(index)
        index = previous[index]
    return result[::-1]


def _block_texts(raw: dict[str, Any]) -> Iterator[str]:
    """Yield every piece of a block that may open a page: text, image, or caption."""
    for text in (raw.get("content"), *(c.get("content") for c in raw.get("captions") or [])):
        if isinstance(text, str) and text.strip():
            yield text.strip()
    if raw.get("image_source"):
        yield f"![]({raw['image_source']})"


def _bbox(raw: Any) -> BBox:
    if isinstance(raw, list) and len(raw) == 4:
        left, top, right, bottom = (float(value) for value in raw)
        return left, top, right, bottom
    return 0.0, 0.0, 0.0, 0.0
