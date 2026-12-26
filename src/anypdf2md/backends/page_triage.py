"""Finds the pages that MinerU can read without its AI models.

Plain pages of a digital PDF come out of the "flash" tier at least as well as from the others, in
less time and memory. Everything in doubt is left for the full tier: tables, formulas, figures,
scans, and any page that cannot be inspected.
"""

from __future__ import annotations

import ctypes
import html
import re
import unicodedata
from collections.abc import Iterable, Sequence
from itertools import groupby
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from anypdf2md.backends.mineru_layout import Block

_MIN_TEXT = 20
_MAX_IMAGE_AREA = 0.05  # Share of the page: a coat of arms or a logo, but not a figure
_MAX_DRAWN_PATHS = 40  # Underlines and borders, but not a chart or a table grid
_MAX_DEPTH = 4
_FONT_NAME_BYTES = 128
_MATH_FONT_RE = re.compile(
    r"CMMI|CMSY|CMEX|MSAM|MSBM|EUFM|MTMI|MTSY|MTEX|RSFS|TXSY|PXSY|Math|Symbol", re.IGNORECASE
)
_PLAIN_KINDS = frozenset(
    {
        "text",
        "doc_title",
        "paragraph_title",
        "header",
        "footer",
        "page_number",
        "aside_text",
        "page_aside_text",
        "page_footnote",
        "ref_text",
        "image",  # Only small ones get here
    }
)
_BODY_KINDS = frozenset({"text", "doc_title", "paragraph_title"})
_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_NOT_LETTER_RE = re.compile(r"[\W_]+")
# A block that is not a table, figure, or page marker
_PROSE_RE = re.compile(r"(?!<!--|<table|!\[|\||\$\$|```)")
_HEADING_RE = re.compile(r"#{1,6} ")
_STOPS_MIDWAY_RE = re.compile(r"[^\W\d_],?\Z")
# Lower case, but not the item of a list, such as "b) ..."
_GOES_ON_RE = re.compile(r"(?!\w{1,4}[).] )[a-zß-öø-ÿ]")
_RUNNING_PAGES = 3
_PLACE_DIGITS = 2  # Of positions from 0 to 1
_TABLE_COLUMNS = 3  # Two texts side by side are usually the columns of the page


def plain_page_candidates(pdf_path: Path) -> list[int]:
    """Return the one-based pages that look plain, judging only by what is drawn on them."""
    with pdfium.PdfDocument(pdf_path) as pdf:
        return [index + 1 for index in range(len(pdf)) if _looks_plain(pdf, index)]


def plain_pages(blocks: Iterable[Block], pdf_path: Path) -> list[int]:
    """Return the pages that the "flash" tier read well.

    They have nothing but text and small images, and every text has its letters in the order of
    the PDF, because this tier can shuffle the words of a justified line.
    """
    pages = groupby(sorted(blocks, key=lambda block: block.page), key=lambda block: block.page)
    result = []
    with pdfium.PdfDocument(pdf_path) as pdf:
        for number, group in pages:
            found = list(group)
            if _has_only_text(found) and _keeps_order(found, pdf[number - 1]):
                result.append(number)
    return result


def join_cut_paragraphs(markdown: str) -> str:
    """Join paragraphs that the "flash" tier divides where the font or the spacing changes."""
    blocks: list[str] = []
    for block in markdown.split("\n\n"):
        if blocks and _is_cut(blocks[-1], block):
            # A heading that stops in the middle of a sentence was never a heading
            blocks[-1] = f"{_HEADING_RE.sub('', blocks[-1], count=1)} {block}"
        else:
            blocks.append(block)
    return "\n\n".join(blocks)


def format_pages(pages: Sequence[int]) -> str:
    """Write pages in the format of `mineru-kit --pages`, such as `1-3,7`."""
    runs: list[list[int]] = []
    for page in sorted(pages):
        if runs and page == runs[-1][1] + 1:
            runs[-1][1] = page
        else:
            runs.append([page, page])
    return ",".join(str(start) if start == end else f"{start}-{end}" for start, end in runs)


def without_running_images(markdown: str, blocks: Sequence[Block]) -> tuple[str, list[Block]]:
    """Keep only the first copy of a logo that is in the same place of many pages.

    The other tiers see it as part of the header, but "flash" writes it on every page.
    """
    places: dict[tuple[float, ...], list[Block]] = {}
    for block in blocks:
        if block.kind == "image" and block.image:
            place = tuple(round(value, _PLACE_DIGITS) for value in block.bbox)
            places.setdefault(place, []).append(block)
    copies = [
        block for group in places.values() if len(group) >= _RUNNING_PAGES for block in group[1:]
    ]
    for block in copies:
        markdown = markdown.replace(f"![]({block.image})\n\n", "").replace(
            f"\n\n![]({block.image})", ""
        )
    dropped = {id(block) for block in copies}
    return markdown, [block for block in blocks if id(block) not in dropped]


def _looks_plain(pdf: pdfium.PdfDocument, index: int) -> bool:
    try:
        page = pdf[index]
        if page.get_rotation() or page.get_textpage().count_chars() < _MIN_TEXT:
            return False
        width, height = page.get_size()
        paths, image_area = 0, 0.0
        for item in page.get_objects(max_depth=_MAX_DEPTH):
            if item.type == pdfium_c.FPDF_PAGEOBJ_PATH:
                paths += 1
            elif item.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
                image_area += _area(item) / (width * height)
            elif item.type == pdfium_c.FPDF_PAGEOBJ_TEXT and _MATH_FONT_RE.search(_font(item)):
                return False
            if paths > _MAX_DRAWN_PATHS or image_area > _MAX_IMAGE_AREA:
                return False
    except (pdfium.PdfiumError, ZeroDivisionError):
        return False
    return True


def _area(item: pdfium.PdfObject) -> float:
    left, bottom, right, top = (ctypes.c_float() for _ in range(4))
    if not pdfium_c.FPDFPageObj_GetBounds(item.raw, left, bottom, right, top):
        return float("inf")  # Unknown size: leave the page to the full tier
    return abs((right.value - left.value) * (top.value - bottom.value))


def _font(item: pdfium.PdfObject) -> str:
    font = pdfium_c.FPDFTextObj_GetFont(item.raw)
    if not font:
        return ""
    name = ctypes.create_string_buffer(_FONT_NAME_BYTES)
    pdfium_c.FPDFFont_GetBaseFontName(font, name, _FONT_NAME_BYTES)
    return name.value.decode("utf-8", errors="replace")


def _is_cut(first: str, second: str) -> bool:
    if not (_PROSE_RE.match(first) and _PROSE_RE.match(second)):
        return False
    before, after = (_TAG_RE.sub("", text).replace("*", "").strip() for text in (first, second))
    return bool(_STOPS_MIDWAY_RE.search(before) and _GOES_ON_RE.match(after))


def _keeps_order(blocks: list[Block], page: pdfium.PdfPage) -> bool:
    printed = _letters(page.get_textpage().get_text_range())
    return all(
        _letters(html.unescape(_TAG_RE.sub("", _LINK_RE.sub(r"\1", block.texts[0])))) in printed
        for block in blocks
        if block.texts and block.kind != "image" and not block.is_running
    )


def _letters(text: str) -> str:
    return _NOT_LETTER_RE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def _has_only_text(blocks: list[Block]) -> bool:
    if any(block.kind not in _PLAIN_KINDS for block in blocks):
        return False
    body = [block for block in blocks if block.kind in _BODY_KINDS]
    return all(_columns_beside(block, body) < _TABLE_COLUMNS for block in body)


def _columns_beside(block: Block, body: list[Block]) -> int:
    """Count the texts, side by side, in the row of this one: a table without lines has many."""
    middle = (block.bbox[1] + block.bbox[3]) / 2
    row = sorted((b for b in body if b.bbox[1] <= middle <= b.bbox[3]), key=lambda b: b.bbox[0])
    columns, right = 0, -1.0
    for item in row:
        if item.bbox[0] >= right:
            columns += 1
            right = item.bbox[2]
    return columns
