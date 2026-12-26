"""Repairs the text that MinerU's "flash" tier writes, using the position of each block."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageChops

from anypdf2md.backends.light_headings import is_upper, plain_text
from anypdf2md.backends.mineru_layout import BODY_TYPES, BBox, Block
from anypdf2md.backends.text_layer import Line, union, vertical_overlap

_HEADING_RE = re.compile(r"#{1,6} ")
_STOPS_MIDWAY_RE = re.compile(r"[^\W\d_],?\Z")
# Lower case, but not the item of a list, such as "b) ..." or "ii - ..."
_GOES_ON_RE = re.compile(
    r"(?!(?:\w{1,4}[).]|[ivxlc]+\s?[-\u2013\u2014]|\w\s?[-\u2013\u2014]) )[a-zß-öø-ÿ]"
)
_MAX_LINE_GAP = 1.5  # In heights of the line
_SAME_ROW = 0.6
_SLACK = 0.01  # Share of the page width
_RUNNING_PAGES = 3
_PLACE_DIGITS = 2  # Of positions from 0 to 1
_THUMBNAIL = (64, 64)
_MAX_GRAY_DIFFERENCE = 32


def join_cut_paragraphs(
    markdown: str, blocks: Sequence[Block], lines: Mapping[int, Sequence[Line]]
) -> str:
    """Join paragraphs that the "flash" tier divides where the font or the spacing changes.

    The blocks must be located in the Markdown. A paragraph is only cut when its last line is full:
    the next word had no space there, and starts the line below. A title or an item of a list
    ends before that.
    """
    body = [block for block in blocks if block.kind in BODY_TYPES]
    placed = sorted(
        (
            (block.start, block)
            for block in body
            if block.start is not None and block.opens_paragraph
        ),
        key=lambda item: item[0],
    )
    edits: dict[int, tuple[int, str]] = {}
    for (first_start, first), (second_start, second) in pairwise(placed):
        if (
            first.page == second.page
            and not markdown[first.end : second_start].strip()
            and _reads_on(markdown[first_start : first.end], markdown[second_start : second.end])
            and _is_full(first, second, body, lines.get(first.page, ()))
        ):
            for start in (first_start, second_start):
                if mark := _HEADING_RE.match(markdown, start):
                    edits[start] = (mark.end(), "")
            edits[first.end] = (second_start, " ")
    for start, (end, text) in sorted(edits.items(), reverse=True):
        markdown = markdown[:start] + text + markdown[end:]
    return markdown


def without_running_images(
    markdown: str, blocks: Sequence[Block], image_root: Path
) -> tuple[str, list[Block]]:
    """Keep only the first copy of a logo that is in the same place of many pages.

    The other tiers see it as part of the header, but "flash" writes it on every page. Different
    pictures in the same place, such as signatures, are all kept.
    """
    places: dict[tuple[float, ...], list[Block]] = {}
    for block in blocks:
        if block.kind == "image" and block.image:
            place = tuple(round(value, _PLACE_DIGITS) for value in block.bbox)
            places.setdefault(place, []).append(block)
    copies: list[Block] = []
    for group in places.values():
        if len(group) >= _RUNNING_PAGES:
            copies += _copies(group, image_root)
    for block in copies:
        markdown = markdown.replace(f"![]({block.image})\n\n", "").replace(
            f"\n\n![]({block.image})", ""
        )
    dropped = {id(block) for block in copies}
    return markdown, [block for block in blocks if id(block) not in dropped]


def _copies(group: Sequence[Block], image_root: Path) -> list[Block]:
    """Return the pictures that repeat one before them, when it is on enough pages."""
    looks: list[tuple[Image.Image, list[Block]]] = []
    for block in group:
        try:
            with Image.open(image_root / block.image) as image:
                look = image.convert("L").resize(_THUMBNAIL)
        except (OSError, ValueError):
            continue
        for known, same in looks:
            if max(ImageChops.difference(look, known).tobytes()) <= _MAX_GRAY_DIFFERENCE:
                same.append(block)
                break
        else:
            looks.append((look, [block]))
    return [block for _, same in looks if len(same) >= _RUNNING_PAGES for block in same[1:]]


def _reads_on(first: str, second: str) -> bool:
    before, after = plain_text(first), plain_text(second)
    if is_upper(before) and not is_upper(after):
        return False  # The header of a page, and the text that comes from the page before
    return bool(_STOPS_MIDWAY_RE.search(before) and _GOES_ON_RE.match(after))


def _is_full(first: Block, second: Block, body: Sequence[Block], lines: Sequence[Line]) -> bool:
    row = _last_row(first.bbox, lines)
    if not row:
        return False
    left, top, right, bottom = union(row)
    gap = second.bbox[1] - first.bbox[3]
    if not -(bottom - top) < gap < (bottom - top) * _MAX_LINE_GAP:
        return False
    margin = max(
        block.bbox[2]
        for block in body
        if block.page == first.page and block.bbox[0] < right and block.bbox[2] > left
    )
    letters = sum(len(line.text) for line in row)
    next_word = plain_text("\n".join(second.texts)).split()[0]
    return margin - right < (right - left) / letters * (len(next_word) + 1) + _SLACK


def _last_row(box: BBox, lines: Sequence[Line]) -> list[Line]:
    inside = [
        line
        for line in lines
        if box[0] - _SLACK <= (line.box[0] + line.box[2]) / 2 <= box[2] + _SLACK
        and box[1] <= (line.box[1] + line.box[3]) / 2 <= box[3]
    ]
    if not inside:
        return []
    last = max(inside, key=lambda line: line.box[3])
    return [line for line in inside if vertical_overlap(line.box, last.box) >= _SAME_ROW]
