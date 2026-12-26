"""Puts back what MinerU leaves out of its Markdown, using the PDF itself.

- Text that no detected block covers, such as the short alternatives of an exam question.
- Headers and footers that do not repeat, such as the title of a form (`general` documents only).
- A picture of what could not be read as text: stacked fractions, large scanned tables that may
  hide drawings, and scanned pages without any detected block.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median

import pypdfium2 as pdfium

from anypdf2md.backends.mineru_layout import BBox, Block, page_starts
from anypdf2md.page_markers import page_marker
from anypdf2md.pdf_pages import contrast, is_blank, render
from anypdf2md.postprocess.active_content import escape_plain_text

_MARGIN = 0.006
_MIN_TEXT_LAYER = 20
_LARGE_TABLE_AREA = 0.1
_CROP_DPI = 150
_MIN_CUT_TEXT = 12
_VISIBILITY_SCALE = 1.5
_MIN_TEXT_CONTRAST = 24
_CHUNK = 6
_SIMILAR_ABSENT = 0.2  # Share of a line that must be absent when the line next to it is new
_PIECES_APART = 3  # Chunks of a line that are written, but away from the rest of it
_PIECES_REACH = 1.25  # Size of that place, in lengths of the line
_WORD_GAP = 0.012  # Share of the page width
_COPY_TOLERANCE = 0.15  # Share of the text height
_MAX_NEW_SHARE = 0.2  # Letters of a header that are not in any repeated line
_EDGE = 0.12  # Share of the page height where headers and footers are
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


@dataclass(frozen=True, slots=True)
class _Line:
    text: str
    box: BBox


@dataclass(order=True, slots=True)
class _Insertion:
    offset: int
    page: int
    order: int
    text: str = field(compare=False)


class MissingContentRecovery:
    """Rebuilds the Markdown of one MinerU bundle with page markers and recovered content."""

    def __init__(self, markdown: str, blocks: Sequence[Block], image_root: Path) -> None:
        self._markdown = markdown
        self._blocks = blocks
        self._image_root = image_root
        self._starts = page_starts(blocks)
        self._insertions: list[_Insertion] = []
        self.warnings: list[str] = []

    def run(
        self, pdf_path: Path, pages: Iterable[int], *, trust_text_layer: bool, running_text: bool
    ) -> str:
        """`running_text` also restores headers and footers that do not repeat."""
        for page, offset in self._starts.items():
            self._insertions.append(_Insertion(offset, page, 0, page_marker(page)))
        with pdfium.PdfDocument(pdf_path) as pdf:
            numbers = [number for number in pages if 1 <= number <= len(pdf)]
            # These pages may be only a part of the PDF, too few to show what repeats
            layers = {index + 1: _text_lines(pdf[index]) for index in range(len(pdf))}
            if running_text:
                self._restore_running_text(_repeated_lines(layers, minimum=2))
            repeated = _repeated_lines(layers)
            for number in numbers:
                has_text = sum(len(line.text) for line in layers[number]) >= _MIN_TEXT_LAYER
                if not has_text:
                    self._keep_scanned_parts(pdf[number - 1], number)
                elif trust_text_layer:
                    lines = [
                        line
                        for line in layers[number]
                        if not (_is_at_edge(line) and _shape(line.text) in repeated)
                    ]
                    lines = _visible(pdf[number - 1], lines)
                    self._recover_lines(pdf[number - 1], number, lines)
                    self._check_tables(number, lines)
        return self._apply()

    def _apply(self) -> str:
        result, cursor = "", 0
        for item in sorted(self._insertions):
            before = self._markdown[cursor : item.offset].strip("\n")
            result += f"{before}\n\n{item.text}\n\n" if before else f"{item.text}\n\n"
            cursor = item.offset
        return (result + self._markdown[cursor:].strip("\n")).strip()

    def _page_blocks(self, page: int) -> list[Block]:
        return [block for block in self._blocks if block.page == page]

    def _restore_running_text(self, repeated: set[str]) -> None:
        running = [b for b in self._blocks if b.kind in {"header", "footer"} and b.texts]
        texts = [_LINK_RE.sub(r"\1", block.texts[0]).strip() for block in running]
        for block, text in zip(running, texts, strict=True):
            # The first page keeps its header, which may be the only place with the title
            is_first = block.page == 1 and block.kind == "header"
            others = (t for b, t in zip(running, texts, strict=True) if b.page != block.page)
            if len(_plain(text)) < 4:
                continue
            if not is_first and (
                _is_made_of(text, repeated) or any(_similar(text, other) for other in others)
            ):
                continue
            if _plain(text) in _plain(self._page_text(block.page)):
                continue
            is_header = block.kind == "header"
            order = 1 if is_header else 9
            offset = self._page_start(block.page) if is_header else self._page_end(block.page)
            self._insertions.append(_Insertion(offset, block.page, order, text))

    def _recover_lines(self, page: pdfium.PdfPage, number: int, lines: list[_Line]) -> None:
        blocks = self._page_blocks(number)
        covered = [x for x in lines if any(_covers(block.bbox, x.box) for block in blocks)]
        missing = [line for line in lines if line not in covered]
        # A paragraph that crosses pages belongs to the block of the previous page
        nearby = self._markdown[self._page_start(number - 1) : self._page_start(number + 1)]
        written = _plain(_LINK_RE.sub(r"\1", nearby))
        new = _new_lines(_segments(missing), written)
        recovered: list[str] = []
        for cluster in _clusters(new, blocks):
            if sum(len(_plain(line.text)) for line in cluster) < 3:
                continue
            # A block that cuts a sentence leaves loose words, so only a picture makes sense
            is_cut = any(_is_neighbor(line.box, x.box) for line in cluster for x in covered)
            if is_cut and sum(len(_plain(line.text)) for line in cluster) < _MIN_CUT_TEXT:
                continue  # Usually a loose symbol of a formula at the edge of its block
            rows = (
                []
                if is_cut
                else [escape_plain_text(row) for row in _join_sentences(_rows(cluster))]
            )
            text = "\n\n".join(rows) if rows else self._crop(page, number, _union(cluster))
            self._insertions.append(_Insertion(self._anchor(number, cluster), number, 5, text))
            recovered.append(" ".join(rows) if rows else "picture")
        if recovered:
            sample = "; ".join(recovered)[:80]
            self.warnings.append(
                f"Page {number}: text missing from the MinerU result was recovered from the PDF. "
                f"Check its position: {sample!r}"
            )

    def _check_tables(self, number: int, lines: list[_Line]) -> None:
        """Restore text that a table covers on the page but does not have in its cells."""
        for block in self._page_blocks(number):
            if block.kind != "table" or not block.image or block.start is None:
                continue
            nearby = self._markdown[self._page_start(number) : self._page_start(number + 1)]
            written = _plain(_HTML_TAG_RE.sub("", nearby))
            inside = _segments([line for line in lines if _covers(block.bbox, line.box)])
            lost = [
                line.text
                for line in sorted(inside, key=lambda item: item.box[1])
                if _letter_count(line.text) >= _MIN_CUT_TEXT
                and not _is_garbled(line.text)
                and _is_new(line.text, written)
                and _has_absent_word(line.text, written)
            ]
            if not lost:
                continue
            picture = f"![Table from page {number}]({block.image})"
            text = "\n\n".join([*map(escape_plain_text, lost), picture])
            self._insertions.append(_Insertion(block.end, number, 5, text))
            self.warnings.append(
                f"Page {number}: a table was read without part of its text, which was added below "
                f"it with a picture: {'; '.join(lost)[:80]!r}"
            )

    def _keep_scanned_parts(self, page: pdfium.PdfPage, number: int) -> None:
        blocks = [block for block in self._page_blocks(number) if not block.is_running]
        if not blocks:
            if is_blank(page):
                return
            picture = self._crop(page, number, (0.0, 0.0, 1.0, 1.0))
            offset = self._page_start(number)
            self._insertions.append(_Insertion(offset, number, 0, page_marker(number)))
            self._insertions.append(_Insertion(offset, number, 5, picture))
            self.warnings.append(f"Page {number}: nothing was read, so a picture was kept.")
            return
        for block in blocks:
            left, top, right, bottom = block.bbox
            is_large = (right - left) * (bottom - top) >= _LARGE_TABLE_AREA
            if block.kind == "table" and block.image and block.start is not None and is_large:
                self._insertions.append(
                    _Insertion(block.end, number, 5, f"![Scanned table]({block.image})")
                )

    def _crop(self, page: pdfium.PdfPage, number: int, box: BBox) -> str:
        image = render(page, _CROP_DPI / 72)
        width, height = image.size
        pad = 0.01
        area = (
            int(max(box[0] - pad, 0) * width),
            int(max(box[1] - pad, 0) * height),
            int(min(box[2] + pad, 1) * width),
            int(min(box[3] + pad, 1) * height),
        )
        name = f"images/recovered_p{number}_{len(self._insertions)}.png"
        (self._image_root / "images").mkdir(parents=True, exist_ok=True)
        image.crop(area).save(self._image_root / name)
        return f"![Picture from page {number}]({name})"

    def _anchor(self, number: int, cluster: list[_Line]) -> int:
        """Return the end of the closest block above, in the same column."""
        left, top, right, _ = _union(cluster)
        placed = [b for b in self._page_blocks(number) if b.start is not None]
        above = [
            block
            for block in placed
            if block.bbox[3] <= top + 0.01 and min(block.bbox[2], right) > max(block.bbox[0], left)
        ]
        if above:
            return max(above, key=lambda block: block.bbox[3]).end
        return self._page_start(number)

    def _page_start(self, number: int) -> int:
        later = [offset for page, offset in self._starts.items() if page >= number]
        return min(later, default=len(self._markdown))

    def _page_end(self, number: int) -> int:
        ends = [b.end for b in self._page_blocks(number) if b.start is not None]
        return max(ends, default=self._page_start(number))

    def _page_text(self, number: int) -> str:
        pieces = (text for block in self._page_blocks(number) for text in block.texts)
        running = {t for b in self._page_blocks(number) if b.is_running for t in b.texts}
        return " ".join(piece for piece in pieces if piece not in running)


def _text_lines(page: pdfium.PdfPage) -> list[_Line]:
    if page.get_rotation():
        return []  # Positions would not match the blocks
    left, bottom, right, top = page.get_cropbox()
    width, height = right - left, top - bottom
    if width <= 0 or height <= 0:
        return []
    text_page = page.get_textpage()
    rects = [text_page.get_rect(index) for index in range(text_page.count_rects())]
    unique = _without_overlaps(rects)
    # Each copy of a repeated text also returns the letters of the other copies
    letters = _unique_letters(text_page) if len(unique) < len(rects) else None
    lines: list[_Line] = []
    for x0, y0, x1, y1 in unique:
        raw = (
            text_page.get_text_bounded(x0, y0, x1, y1)
            if letters is None
            else _text_inside(letters, (x0, y0, x1, y1))
        )
        text = " ".join(raw.split())
        box = (
            (x0 - left) / width,
            (top - y1) / height,
            (x1 - left) / width,
            (top - y0) / height,
        )
        if not text or not (0 <= box[0] <= 1 and 0 <= box[1] <= 1):
            continue
        # Fonts with extra spacing come as one piece per letter
        if lines and _is_same_word(lines[-1].box, box, width / height):
            last = lines.pop()
            line = _Line(last.text + text, last.box)
            lines.append(_Line(line.text, _union([line, _Line(text, box)])))
        else:
            lines.append(_Line(text, box))
    return lines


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
            if any(_is_same_place(box, other) for other in near):
                continue
            seen.setdefault((char, row), []).append(box)
        letters.append((char, box))
    return letters


def _text_inside(letters: list[tuple[str, BBox]], rect: BBox) -> str:
    left, bottom, right, top = rect
    return "".join(
        char
        for char, (x0, y0, x1, y1) in letters
        if left <= (x0 + x1) / 2 <= right and bottom <= (y0 + y1) / 2 <= top
    )


def _visible(page: pdfium.PdfPage, lines: list[_Line]) -> list[_Line]:
    """Drop text that a reader cannot see, which may be instructions aimed at an LLM."""
    if not lines:
        return []
    image = render(page, _VISIBILITY_SCALE)
    width, height = image.size
    visible: list[_Line] = []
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
    return _vertical_overlap(left, right) >= 0.6 and abs(gap) < line_height * 0.12


def _is_at_edge(line: _Line) -> bool:
    return line.box[1] < _EDGE or line.box[3] > 1 - _EDGE


def _repeated_lines(layers: dict[int, list[_Line]], minimum: int = 3) -> set[str]:
    counts = Counter(
        shape
        for lines in layers.values()
        for shape in {_shape(x.text) for x in lines if _is_at_edge(x)}
    )
    # One letter alternatives repeat too, so only longer texts can be running headers
    return {shape for shape, count in counts.items() if count >= minimum and len(shape) >= 6}


def _segments(lines: list[_Line]) -> list[_Line]:
    """Join the words of a sentence, since some PDFs store each word on its own."""
    segments: list[_Line] = []
    for line in sorted(lines, key=lambda item: item.box[0]):
        for i, segment in enumerate(segments):
            gap = line.box[0] - segment.box[2]
            if -0.005 <= gap < _WORD_GAP and _vertical_overlap(line.box, segment.box) >= 0.6:
                segments[i] = _Line(f"{segment.text} {line.text}", _union([segment, line]))
                break
        else:
            segments.append(line)
    return segments


def _clusters(lines: list[_Line], blocks: Sequence[Block]) -> list[list[_Line]]:
    """Group lines that are close to each other and not separated by a block."""
    if not lines:
        return []
    height = median(line.box[3] - line.box[1] for line in lines)
    groups: list[list[_Line]] = []
    for line in sorted(lines, key=lambda item: (item.box[1], item.box[0])):
        for group in groups:
            box = _union(group)
            gap_y = max(line.box[1] - box[3], 0)
            gap_x = max(line.box[0] - box[2], box[0] - line.box[2], 0)
            between = (box[0], box[3], box[2], line.box[1])
            # Long texts side by side are columns; short ones may be a letter and its answer
            is_column = min(box[2] - box[0], line.box[2] - line.box[0]) > 0.12
            max_gap_x = 0.0 if is_column else 0.08
            is_near = gap_y <= height * 2.5 and gap_x <= max_gap_x
            if is_near and not _any_between(between, blocks):
                group.append(line)
                break
        else:
            groups.append([line])
    return groups


def _any_between(gap: BBox, blocks: Sequence[Block]) -> bool:
    middle_top, middle_bottom = gap[1], gap[3]
    return any(
        middle_top <= (block.bbox[1] + block.bbox[3]) / 2 <= middle_bottom
        and min(block.bbox[2], gap[2]) > max(block.bbox[0], gap[0])
        for block in blocks
    )


def _rows(cluster: list[_Line]) -> list[str]:
    """Return the text of each row, or nothing when only a picture would be faithful.

    That is the case of stacked text, such as a fraction, and of fonts without usable letters.
    """
    rows: list[list[_Line]] = []
    for line in sorted(cluster, key=lambda item: (item.box[1] + item.box[3]) / 2):
        previous = rows[-1] if rows else []
        overlap = max((_vertical_overlap(line.box, other.box) for other in previous), default=0.0)
        if overlap >= 0.6:
            rows[-1].append(line)
        elif overlap > 0.12:
            return []
        else:
            rows.append([line])
    texts = [" ".join(x.text for x in sorted(row, key=lambda item: item.box[0])) for row in rows]
    return [] if any(_is_garbled(text) for text in texts) else texts


def _is_garbled(text: str) -> bool:
    """Detect unknown letters and words split letter by letter."""
    if "\ufffd" in text or "\ufffe" in text:
        return True
    words = [word for word in text.split() if word[0].isalnum()]
    return len(words) >= 8 and sum(len(word) <= 2 for word in words) > len(words) * 0.7


def _is_new(row: str, written: str) -> bool:
    """Tell whether most of the row is absent from the Markdown.

    Compared in chunks, because formulas and symbols are written differently in LaTeX.
    """
    if _letter_count(row) < 3:
        return bool(_plain(row))
    return _absent_share(row, written) > 0.5 or _is_only_in_pieces(row, written)


def _is_only_in_pieces(row: str, written: str) -> bool:
    """Tell whether all the pieces of a line are written, but never together.

    In the parties of a lawsuit, "APPELLANT: PARTY B" can be lost while "APPELLANT: PARTY A" and
    "PARTY B" are elsewhere on the page. Only the seam between two pieces can be absent: lines with
    formulas or damaged letters have more absent parts and may be written in another way.
    """
    if _letter_count(row) < _MIN_CUT_TEXT:
        return False
    chunks = _chunks(row)
    absent = [index for index, chunk in enumerate(chunks) if chunk not in written]
    if absent and absent[-1] - absent[0] >= _CHUNK - 1:
        return False
    hits = sorted(
        (match.start(), chunk)
        for chunk in set(chunks)
        for match in re.finditer(f"(?={re.escape(chunk)})", written)
    )
    reach = len(_plain(row)) * _PIECES_REACH
    most, first = 0, 0
    inside: Counter[str] = Counter()
    for position, chunk in hits:
        inside[chunk] += 1
        while hits[first][0] < position - reach:
            inside[hits[first][1]] -= 1
            first += 1
        most = max(most, sum(count > 0 for count in inside.values()))
    return len(set(chunks)) - len(absent) - most >= _PIECES_APART


def _absent_share(row: str, written: str) -> float:
    chunks = _chunks(row)
    return sum(chunk not in written for chunk in chunks) / len(chunks)


def _chunks(row: str) -> list[str]:
    text = _plain(row)
    return [text[i : i + _CHUNK] for i in range(max(len(text) - _CHUNK + 1, 1))]


def _new_lines(lines: list[_Line], written: str) -> list[_Line]:
    """Return the lines that are absent from the Markdown.

    A line that only resembles a sentence of a nearby page is kept when it touches a new line,
    since both belong to the same lost paragraph.
    """
    new = [line for line in lines if _is_new(line.text, written)]
    similar = [
        line
        for line in lines
        if line not in new
        and _letter_count(line.text) >= _MIN_CUT_TEXT
        and _absent_share(line.text, written) > _SIMILAR_ABSENT
    ]
    while touching := [x for x in similar if any(_is_next_row(x.box, y.box) for y in new)]:
        new += touching
        similar = [line for line in similar if line not in touching]
    return [line for line in lines if line in new]


def _is_next_row(a: BBox, b: BBox) -> bool:
    gap = max(a[1] - b[3], b[1] - a[3])
    height = min(a[3] - a[1], b[3] - b[1])
    return gap < height and min(a[2], b[2]) > max(a[0], b[0])


def _has_absent_word(text: str, written: str) -> bool:
    """A header row that crosses cells is not lost: each of its words is in some cell."""
    return any(len(word) >= 4 and word not in written for word in map(_plain, text.split()))


def _is_neighbor(a: BBox, b: BBox) -> bool:
    gap = max(a[0] - b[2], b[0] - a[2])
    return _vertical_overlap(a, b) >= 0.6 and gap < 0.015


def _join_sentences(rows: list[str]) -> list[str]:
    """Join a row that continues the previous one."""
    joined: list[str] = []
    for row in rows:
        if joined and row[0].islower() and joined[-1][-1] not in ".;:!?":
            joined[-1] += f" {row}"
        else:
            joined.append(row)
    return joined


def _vertical_overlap(a: BBox, b: BBox) -> float:
    shared = min(a[3], b[3]) - max(a[1], b[1])
    return shared / max(min(a[3] - a[1], b[3] - b[1]), 1e-6)


def _covers(block: BBox, line: BBox) -> bool:
    x, y = (line[0] + line[2]) / 2, (line[1] + line[3]) / 2
    return (
        block[0] - _MARGIN <= x <= block[2] + _MARGIN
        and block[1] - _MARGIN <= y <= block[3] + _MARGIN
    )


def _union(lines: list[_Line]) -> BBox:
    boxes = [line.box for line in lines]
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _letter_count(text: str) -> int:
    return sum(char.isalpha() for char in text)


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _shape(text: str) -> str:
    """Ignore digits, so a header with the page number still counts as repeated."""
    return re.sub(r"[\W\d_]+", "", text).casefold()


def _is_made_of(text: str, repeated: set[str]) -> bool:
    """Tell whether a header, which may have many lines, has almost only repeated ones."""
    shape = rest = _shape(text)
    for line in sorted(repeated, key=len, reverse=True):
        rest = rest.replace(line, "")
    return len(rest) < len(shape) * _MAX_NEW_SHARE


def _similar(a: str, b: str) -> bool:
    a, b = _shape(a), _shape(b)
    if not a or not b:
        return a == b
    if min(len(a), len(b)) >= 6 and (a in b or b in a):
        return True
    return SequenceMatcher(None, a, b).ratio() > 0.8
