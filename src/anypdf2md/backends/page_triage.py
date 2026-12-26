"""Finds the pages that MinerU can read with its light tier.

Plain pages of a digital PDF come out of the "flash" tier about as well as from the others, with
less memory, and in less time on a computer without a GPU. Everything in
doubt is left for the full tier: tables, formulas, figures, scans, forms, and any page that cannot
be inspected.
"""

from __future__ import annotations

import ctypes
import html
import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from itertools import groupby
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from anypdf2md.backends.mineru_layout import BODY_TYPES, Block
from anypdf2md.backends.text_layer import TextLayers, covers, is_at_edge

_MIN_TEXT = 20
_MAX_IMAGE_AREA = 0.05  # Share of the page: a coat of arms or a logo, but not a figure
_MIN_SCAN_AREA = 0.5
_MAX_DRAWN_PATHS = 40  # Underlines and borders, but not a chart or a table grid
_MAX_DEPTH = 4
_FONT_NAME_BYTES = 128
_MATH_FONT_RE = re.compile(
    r"CMMI|CMSY|CMEX|MSAM|MSBM|EUFM|MTMI|MTSY|MTEX|RSFS|TXSY|PXSY|Math|Symbol", re.IGNORECASE
)
_PLAIN_KINDS = BODY_TYPES | {
    "header",
    "footer",
    "page_number",
    "aside_text",
    "page_aside_text",
    "page_footnote",
    "ref_text",
    "image",  # Only small ones get here
}
# Their text is not in the text of the page
_WRITTEN_ANNOTATIONS = frozenset(
    {
        pdfium_c.FPDF_ANNOT_FREETEXT,
        pdfium_c.FPDF_ANNOT_INK,
        pdfium_c.FPDF_ANNOT_STAMP,
        pdfium_c.FPDF_ANNOT_WIDGET,
    }
)
_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_NOT_LETTER_RE = re.compile(r"[\W_]+")
_TABLE_COLUMNS = 3  # Two texts side by side are usually the columns of the page
_MIN_HIDDEN_LETTERS = 3

_Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: _Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


class _TooDeepError(Exception):
    """Something is drawn deeper than the triage looks."""


def plain_page_candidates(pdf_path: Path) -> list[int]:
    """Return the one-based pages that look plain, judging only by what is drawn on them."""
    with pdfium.PdfDocument(pdf_path) as pdf:
        return [index + 1 for index in range(len(pdf)) if _looks_plain(pdf, index)]


def plain_pages(
    blocks: Iterable[Block], pdf_path: Path, layers: TextLayers | None = None
) -> list[int]:
    """Return the pages that the "flash" tier read well.

    They have nothing but visible text and small images, in the order of the PDF: this tier can
    shuffle the words of a justified line, or take the names in a lawsuit away from their roles.
    """
    layers = layers or TextLayers(pdf_path)
    pages = groupby(sorted(blocks, key=lambda block: block.page), key=lambda block: block.page)
    result = []
    with pdfium.PdfDocument(pdf_path) as pdf:
        for number, group in pages:
            found, page = list(group), pdf[number - 1]
            if (
                _has_only_text(found)
                and _keeps_order(found, page)
                and not _shows_hidden_text(found, page, layers)
            ):
                result.append(number)
    return result


def has_scans_with_text(pdf_path: Path, numbers: Iterable[int], layers: TextLayers) -> bool:
    """Tell whether any of these pages is, or may be, a scan with its own text over the picture.

    That text may come from a bad OCR. Without it, MinerU always reads the picture. A signature
    printed at the edge of a scan does not count.
    """
    with pdfium.PdfDocument(pdf_path) as pdf:
        return any(
            sum(len(line.text) for line in layers.lines[number] if not is_at_edge(line))
            >= _MIN_TEXT
            and _is_scan(pdf, number - 1)
            for number in numbers
        )


def _is_scan(pdf: pdfium.PdfDocument, index: int) -> bool:
    try:
        page = pdf[index]
        width, height = page.get_size()
        pictures: float = sum(
            _area(item, matrix)
            for item, matrix in _drawn_items(page)
            if item.type == pdfium_c.FPDF_PAGEOBJ_IMAGE
        )
        return bool(pictures >= width * height * _MIN_SCAN_AREA)
    except (pdfium.PdfiumError, _TooDeepError):
        return True


def _looks_plain(pdf: pdfium.PdfDocument, index: int) -> bool:
    try:
        page = pdf[index]
        if page.get_rotation() or page.get_textpage().count_chars() < _MIN_TEXT:
            return False
        if _has_written_annotation(page):
            return False
        width, height = page.get_size()
        paths, image_area = 0, 0.0
        for item, matrix in _drawn_items(page):
            if item.type == pdfium_c.FPDF_PAGEOBJ_PATH:
                paths += 1
            elif item.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
                image_area += _area(item, matrix) / (width * height)
            elif item.type == pdfium_c.FPDF_PAGEOBJ_TEXT and _MATH_FONT_RE.search(_font(item)):
                return False
            if paths > _MAX_DRAWN_PATHS or image_area > _MAX_IMAGE_AREA:
                return False
    except (pdfium.PdfiumError, ZeroDivisionError, _TooDeepError):
        return False
    return True


def _has_written_annotation(page: pdfium.PdfPage) -> bool:
    for index in range(pdfium_c.FPDFPage_GetAnnotCount(page.raw)):
        annotation = pdfium_c.FPDFPage_GetAnnot(page.raw, index)
        if not annotation:
            return True
        try:
            if pdfium_c.FPDFAnnot_GetSubtype(annotation) not in _WRITTEN_ANNOTATIONS:
                continue
            rect = pdfium_c.FS_RECTF()
            # A digital signature is often a field without size
            if not pdfium_c.FPDFAnnot_GetRect(annotation, rect) or (
                abs(rect.right - rect.left) >= 1 and abs(rect.top - rect.bottom) >= 1
            ):
                return True
        finally:
            pdfium_c.FPDFPage_CloseAnnot(annotation)
    return False


def _drawn_items(page: pdfium.PdfPage) -> Iterator[tuple[pdfium.PdfObject, _Matrix]]:
    """Yield what is drawn on the page, with the matrix that takes it to the page.

    Items inside a form are measured in the space of the form, which may have any scale.
    """
    matrices: dict[int, _Matrix] = {}
    for item in page.get_objects(max_depth=_MAX_DEPTH):
        parent = _IDENTITY if item.container is None else matrices[_address(item.container)]
        if item.type != pdfium_c.FPDF_PAGEOBJ_FORM:
            yield item, parent
            continue
        if item.level == _MAX_DEPTH - 1 and pdfium_c.FPDFFormObj_CountObjects(item.raw):
            raise _TooDeepError
        matrices[_address(item)] = _multiply(item.get_matrix().get(), parent)


def _address(item: pdfium.PdfObject) -> int:
    return ctypes.cast(item.raw, ctypes.c_void_p).value or 0


def _multiply(inner: Sequence[float], outer: _Matrix) -> _Matrix:
    a, b, c, d, e, f = inner
    m, n, o, p, q, r = outer
    return (
        a * m + b * o,
        a * n + b * p,
        c * m + d * o,
        c * n + d * p,
        e * m + f * o + q,
        e * n + f * p + r,
    )


def _area(item: pdfium.PdfObject, matrix: _Matrix) -> float:
    left, bottom, right, top = (ctypes.c_float() for _ in range(4))
    if not pdfium_c.FPDFPageObj_GetBounds(item.raw, left, bottom, right, top):
        return float("inf")  # Unknown size: leave the page to the full tier
    a, b, c, d, _, _ = matrix
    return abs((right.value - left.value) * (top.value - bottom.value) * (a * d - b * c))


def _font(item: pdfium.PdfObject) -> str:
    font = pdfium_c.FPDFTextObj_GetFont(item.raw)
    if not font:
        return ""
    name = ctypes.create_string_buffer(_FONT_NAME_BYTES)
    pdfium_c.FPDFFont_GetBaseFontName(font, name, _FONT_NAME_BYTES)
    return name.value.decode("utf-8", errors="replace")


def _keeps_order(blocks: list[Block], page: pdfium.PdfPage) -> bool:
    printed = _letters(page.get_textpage().get_text_range())
    position = 0
    for block in blocks:
        if not block.texts or block.kind == "image" or block.is_running:
            continue
        text = _block_letters(block)
        found = printed.find(text, position if block.kind in BODY_TYPES else 0)
        if found < 0:
            return False
        if block.kind in BODY_TYPES:
            position = found + len(text)
    return True


def _shows_hidden_text(blocks: list[Block], page: pdfium.PdfPage, layers: TextLayers) -> bool:
    """Tell whether the text has something that a reader cannot see, such as white letters."""
    number = blocks[0].page
    visible = layers.visible(page, number)
    hidden = [line for line in layers.lines[number] if line not in visible]
    return any(
        covers(block.bbox, line.box) and _letters(line.text) in _block_letters(block)
        for line in hidden
        if len(_letters(line.text)) >= _MIN_HIDDEN_LETTERS
        for block in blocks
        if block.texts and not block.is_running
    )


def _block_letters(block: Block) -> str:
    return _letters(html.unescape(_TAG_RE.sub("", _LINK_RE.sub(r"\1", block.texts[0]))))


def _letters(text: str) -> str:
    return _NOT_LETTER_RE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def _has_only_text(blocks: list[Block]) -> bool:
    if any(block.kind not in _PLAIN_KINDS for block in blocks):
        return False
    body = [block for block in blocks if block.kind in BODY_TYPES]
    if any(_is_misplaced(block, body) for block in blocks):
        return False
    return all(_columns_beside(block, body) < _TABLE_COLUMNS for block in body)


def _is_misplaced(block: Block, body: list[Block]) -> bool:
    """Tell whether body text was taken for a header, which is lost, or a footnote, which moves."""
    middle = (block.bbox[1] + block.bbox[3]) / 2
    if block.kind == "header":
        return any(other.bbox[3] <= middle for other in body)
    if block.kind == "page_footnote":
        return any(other.bbox[1] >= middle for other in body)
    return False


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
