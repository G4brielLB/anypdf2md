"""The text that the PDF itself has, by line and position. It is read once per conversion."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import pypdfium2 as pdfium

from anypdf2md.backends.mineru_layout import BBox
from anypdf2md.pdf_pages import contrast, render

_MARGIN = 0.006
_WORD_GAP = 0.012  # Share of the page width
_VISIBILITY_SCALE = 1.5
_MIN_TEXT_CONTRAST = 24
_COPY_TOLERANCE = 0.15  # Share of the text height
_MAX_SHARED = 5  # Letters at the border of two pieces of a line
_TOUCHING = 0.1  # Share of the text height
_EDGE = 0.12  # Share of the page height where headers and footers are


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    box: BBox


class TextLayers:
    """The lines of every page of a PDF, with one-based page numbers.

    Each part of a long PDF needs the whole document, to know which lines repeat.
    """

    def __init__(self, pdf_path: Path) -> None:
        self._pdf_path = pdf_path
        self._repeated: dict[int, set[str]] = {}
        self._visible: dict[int, list[Line]] = {}

    @cached_property
    def lines(self) -> dict[int, list[Line]]:
        with pdfium.PdfDocument(self._pdf_path) as pdf:
            return {index + 1: _text_lines(pdf[index]) for index in range(len(pdf))}

    def visible(self, page: pdfium.PdfPage, number: int) -> list[Line]:
        """Return the lines that a reader can see; others may be instructions aimed at an LLM."""
        if number not in self._visible:
            self._visible[number] = _visible(page, self.lines[number])
        return self._visible[number]

    def repeated(self, minimum: int = 3) -> set[str]:
        """Return the shapes of the lines at the edge of at least `minimum` pages."""
        if minimum not in self._repeated:
            self._repeated[minimum] = _repeated_lines(self.lines, minimum)
        return self._repeated[minimum]


def _text_lines(page: pdfium.PdfPage) -> list[Line]:
    if page.get_rotation():
        return []  # Positions would not match the blocks
    # The crop and media boxes of a page miss the ones inherited from the document
    left, bottom, right, top = page.get_bbox()
    width, height = right - left, top - bottom
    if width <= 0 or height <= 0:
        return []
    text_page = page.get_textpage()
    rects = [text_page.get_rect(index) for index in range(text_page.count_rects())]
    unique = _without_overlaps(rects)
    # Each copy of a repeated text also returns the letters of the other copies
    letters = _unique_letters(text_page) if len(unique) < len(rects) else None
    if letters is None:
        texts = [text_page.get_text_bounded(*rect) for rect in unique]
        texts = _without_shared_letters(text_page, unique, texts)
    else:
        texts = [_text_inside(letters, rect) for rect in unique]
    lines: list[Line] = []
    for (x0, y0, x1, y1), raw in zip(unique, texts, strict=True):
        text = " ".join(raw.split())
        box = (
            (x0 - left) / width,
            (top - y1) / height,
            (x1 - left) / width,
            (top - y0) / height,
        )
        if not (0 <= box[0] <= 1 and 0 <= box[1] <= 1) or not (text or lines):
            continue
        # Fonts with extra spacing come as one piece per letter
        if lines and _is_same_word(lines[-1].box, box, width / height):
            last = lines.pop()
            space = " " if text and raw[:1].isspace() else ""
            # An empty piece only had letters of the one before it, but takes part of the word
            lines.append(Line(last.text + space + text, union([last, Line(text, box)])))
        elif not text:
            continue
        else:
            lines.append(Line(text, box))
    return lines


def join_words(lines: list[Line]) -> list[Line]:
    """Join the words of a sentence, since some PDFs store each word on its own."""
    segments: list[Line] = []
    for line in sorted(lines, key=lambda item: item.box[0]):
        for i, segment in enumerate(segments):
            gap = line.box[0] - segment.box[2]
            if -0.005 <= gap < _WORD_GAP and vertical_overlap(line.box, segment.box) >= 0.6:
                segments[i] = Line(f"{segment.text} {line.text}", union([segment, line]))
                break
        else:
            segments.append(line)
    return segments


def _without_overlaps(rects: list[BBox]) -> list[BBox]:
    """Drop copies of the same text printed on top of each other, as in some court rulings."""
    kept: list[BBox] = []
    buckets: dict[int, list[BBox]] = {}
    for rect in rects:
        row = round(rect[1])
        near = [other for key in (row - 1, row, row + 1) for other in buckets.get(key, [])]
        if any(_is_same_place(rect, other) for other in near):
            continue
        buckets.setdefault(row, []).append(rect)
        kept.append(rect)
    return kept


def _is_same_place(a: BBox, b: BBox) -> bool:
    tolerance = min(a[3] - a[1], b[3] - b[1]) * _COPY_TOLERANCE
    return all(abs(x - y) <= tolerance for x, y in zip(a, b, strict=True))


def _unique_letters(text_page: pdfium.PdfTextPage) -> list[tuple[str, BBox]]:
    """Return the letters in reading order, each one only once per place."""
    letters: list[tuple[str, BBox]] = []
    seen: dict[tuple[str, int], list[BBox]] = {}
    text = [text_page.get_text_range(index, 1) for index in range(text_page.count_chars())]
    for index, char in enumerate(text):
        box = text_page.get_charbox(index)
        if char.strip():
            row = round(box[1])
            near = [other for key in (row - 1, row, row + 1) for other in seen.get((char, key), [])]
            # The letters of a ligature, such as "ff", have the same place and come together
            is_ligature = char == "f" and bool(letters) and letters[-1] == (char, box)
            if not is_ligature and any(_is_same_place(box, other) for other in near):
                continue
            seen.setdefault((char, row), []).append(box)
        letters.append((char, box))
    return letters


def _without_shared_letters(
    text_page: pdfium.PdfTextPage, rects: list[BBox], texts: list[str]
) -> list[str]:
    """Drop the letters that a piece of a line repeats from the piece before it.

    Two pieces that touch, such as a ligature and the rest of its word, both return the letters at
    their border: "effect" would become "effeffect".
    """
    result = list(texts)
    for index in range(1, len(rects)):
        left, right = rects[index - 1], rects[index]
        height = min(left[3] - left[1], right[3] - right[1])
        shared_height = min(left[3], right[3]) - max(left[1], right[1])
        if abs(right[0] - left[2]) >= height * _TOUCHING or shared_height <= height * 0.5:
            continue
        before, after = texts[index - 1], texts[index]
        sizes = [
            size
            for size in range(min(len(before), len(after), _MAX_SHARED), 0, -1)
            if before.endswith(after[:size]) and after[:size].strip()
        ]
        if not sizes:
            continue
        both = "".join(text_page.get_text_bounded(*_around(left, right)).split())
        for size in sizes:
            if "".join((before + after[size:]).split()) == both:
                # A space at the border still separates the two pieces
                result[index] = after[size - 1 if after[size - 1].isspace() else size :]
                break
    return result


def _around(a: BBox, b: BBox) -> BBox:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _text_inside(letters: list[tuple[str, BBox]], rect: BBox) -> str:
    left, bottom, right, top = rect
    return "".join(
        char
        for char, (x0, y0, x1, y1) in letters
        if left <= (x0 + x1) / 2 <= right and bottom <= (y0 + y1) / 2 <= top
    )


def _visible(page: pdfium.PdfPage, lines: list[Line]) -> list[Line]:
    """Drop text that a reader cannot see, which may be instructions aimed at an LLM."""
    if not lines:
        return []
    image = render(page, _VISIBILITY_SCALE)
    width, height = image.size
    visible: list[Line] = []
    for line in lines:
        left, top = int(line.box[0] * width), int(line.box[1] * height)
        right = max(int(line.box[2] * width) + 1, left + 1)
        bottom = max(int(line.box[3] * height) + 1, top + 1)
        if contrast(image.crop((left, top, right, bottom))) >= _MIN_TEXT_CONTRAST:
            visible.append(line)
    return visible


def _is_same_word(left: BBox, right: BBox, aspect: float) -> bool:
    gap = (right[0] - left[2]) * aspect
    line_height = max(left[3] - left[1], right[3] - right[1])
    return vertical_overlap(left, right) >= 0.6 and abs(gap) < line_height * 0.12


def is_at_edge(line: Line) -> bool:
    return line.box[1] < _EDGE or line.box[3] > 1 - _EDGE


def _repeated_lines(layers: dict[int, list[Line]], minimum: int) -> set[str]:
    counts = Counter(
        shape
        for lines in layers.values()
        for shape in {shape_of(x.text) for x in lines if is_at_edge(x)}
    )
    # One letter alternatives repeat too, so only longer texts can be running headers
    return {shape for shape, count in counts.items() if count >= minimum and len(shape) >= 6}


def vertical_overlap(a: BBox, b: BBox) -> float:
    shared = min(a[3], b[3]) - max(a[1], b[1])
    return shared / max(min(a[3] - a[1], b[3] - b[1]), 1e-6)


def union(lines: list[Line]) -> BBox:
    boxes = [line.box for line in lines]
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def shape_of(text: str) -> str:
    """Ignore digits, so a header with the page number still counts as repeated."""
    return re.sub(r"[\W\d_]+", "", text).casefold()


def covers(block: BBox, line: BBox) -> bool:
    x, y = (line[0] + line[2]) / 2, (line[1] + line[3]) / 2
    return (
        block[0] - _MARGIN <= x <= block[2] + _MARGIN
        and block[1] - _MARGIN <= y <= block[3] + _MARGIN
    )
