"""Puts back what MinerU leaves out of its Markdown, using the PDF itself.

- Text that no detected block covers, such as the short alternatives of an exam question.
- Headers and footers that do not repeat, such as the title of a form, and one copy of those that
  repeat at the edge of the pages, such as a signature (`general` documents only).
- Digital signatures, stamps, and text boxes that lie over the page, outside its own text.
- A picture of what could not be read as text: stacked fractions, large scanned tables that may
  hide drawings, and scanned pages without any detected block.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import cached_property
from pathlib import Path
from statistics import median

import pypdfium2 as pdfium

from anypdf2md.backends.mineru_layout import BODY_TYPES, BBox, Block, page_starts
from anypdf2md.backends.running_lines import is_evidence, last_copies
from anypdf2md.backends.text_layer import (
    Line,
    TextLayers,
    covers,
    is_at_edge,
    join_words,
    shape_of,
    union,
    vertical_overlap,
)
from anypdf2md.page_markers import page_marker
from anypdf2md.pdf_pages import filled_fields, is_blank, render, stamps
from anypdf2md.postprocess.active_content import escape_plain_text
from anypdf2md.running_copies import has_amount, is_copy

_MIN_TEXT_LAYER = 20
_LARGE_TABLE_AREA = 0.1
_CROP_DPI = 150
_MIN_CUT_TEXT = 12
_CHUNK = 6
_SIMILAR_ABSENT = 0.2  # Share of a line that must be absent when the line next to it is new
_PIECES_APART = 3  # Chunks of a line that are written, but away from the rest of it
_PIECES_REACH = 1.25  # Size of that place, in lengths of the line
_MIN_LOST_SHARE = 0.5  # Share of a line that must be absent when the copies of others are taken
_TAKEN = "\n"  # Never in a text without spaces
_MIN_ID_DIGITS = 8  # A number this long identifies something, such as a lawsuit or a document
_MAX_NEW_SHARE = 0.2  # Letters of a header that are not in any repeated line
# How similar two headers are when one is a copy of the other. In the text of the PDF, "8. DUTIES OF
# THE BUYER" and "9. DUTIES OF THE SELLER" are not; OCR reads each copy in a different way.
_SAME_TEXT = 0.95
_SAME_OCR = 0.8
_ASIDE_TYPES = {"aside_text", "page_aside_text"}
_MARKUP = ("$", "<", "](", "`")
# The hash or the identifier of a signed document, without its hyphens
_CODE_RE = re.compile(r"(?=[a-f]*\d)(?=\d*[a-f])[0-9a-f]{32,}")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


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
        self,
        pdf_path: Path,
        pages: Iterable[int],
        *,
        trust_text_layer: bool,
        running_text: bool,
        layers: TextLayers | None = None,
        copies: Mapping[int, list[Line]] | None = None,
    ) -> str:
        """`running_text` also restores headers and footers, each repeated one only once.

        `layers` and `copies` avoid reading the whole PDF again for each part of it.
        """
        layers = layers or TextLayers(pdf_path)
        for page, offset in self._starts.items():
            self._insertions.append(_Insertion(offset, page, 0, page_marker(page)))
        with pdfium.PdfDocument(pdf_path) as pdf:
            numbers = [number for number in pages if 1 <= number <= len(pdf)]
            if running_text:
                # Without a text layer to trust, the last footer comes from what MinerU read
                has_layer = trust_text_layer and bool(layers.lines[len(pdf)])
                last_page = 0 if has_layer else len(pdf)
                self._restore_running_text(
                    layers.repeated(minimum=2),
                    last_page,
                    is_scan=not trust_text_layer,
                )
            known: Mapping[int, list[Line]] = {}
            if trust_text_layer:
                minimum = 2 if running_text else 1
                known = last_copies(layers, minimum=minimum) if copies is None else copies
            found = {number: known[number] for number in numbers if number in known}
            if running_text:
                self._keep_last_copies(pdf, found, layers)
            repeated = layers.repeated()
            for number in numbers:
                has_text = sum(len(line.text) for line in layers.lines[number]) >= _MIN_TEXT_LAYER
                if not has_text:
                    self._keep_scanned_parts(pdf[number - 1], number)
                elif trust_text_layer:
                    lines = [
                        line
                        for line in layers.visible(pdf[number - 1], number)
                        if not (is_at_edge(line) and shape_of(line.text) in repeated)
                    ]
                    self._recover_lines(pdf[number - 1], number, lines, layers)
                    self._check_tables(number, lines)
            if not running_text:
                self._warn_about_evidence(pdf, numbers, found if trust_text_layer else None, layers)
        self._restore_stamps(pdf_path, numbers)
        self._warn_about_fields(pdf_path, numbers)
        self._mark_recovered_pages()
        return self._apply()

    def _mark_recovered_pages(self) -> None:
        """Give a marker to a page that only has recovered text, which is not of the page before."""
        marked = {item.page for item in self._insertions if item.order == 0}
        first: dict[int, int] = {}
        for item in self._insertions:
            if item.page not in marked:
                first[item.page] = min(item.offset, first.get(item.page, item.offset))
        for page, offset in first.items():
            self._insertions.append(_Insertion(offset, page, 0, page_marker(page)))

    def _restore_stamps(self, pdf_path: Path, numbers: Iterable[int]) -> None:
        unread: dict[str, dict[int, int]] = {}
        for number, items in stamps(pdf_path, numbers).items():
            for item in items:
                if not _plain(item.text) or _is_garbled(item.text):
                    kind = "digital signature" if item.is_signature else "stamp"
                    pages = unread.setdefault(kind, {})
                    pages[number] = pages.get(number, 0) + 1
                elif not self._is_written(item.text):
                    text = escape_plain_text(item.text)
                    self._insertions.append(_Insertion(self._page_end(number), number, 8, text))
        for kind, pages in unread.items():
            for number, count in pages.items():
                subject = f"a {kind} has" if count == 1 else f"{count} {kind}s have"
                rest = "it is" if count == 1 else "they are"
                self.warnings.append(
                    f"Page {number}: {subject} no text that can be read, so {rest} not in the "
                    "result. Check the original PDF."
                )

    def _warn_about_fields(self, pdf_path: Path, numbers: Iterable[int]) -> None:
        for number, values in filled_fields(pdf_path, numbers).items():
            if lost := [value for value in values if _plain(value) and not self._is_written(value)]:
                self.warnings.append(
                    f"Page {number}: what was typed in a form field is missing from the text: "
                    f"{'; '.join(lost)[:160]!r}"
                )

    def _apply(self) -> str:
        result, cursor = "", 0
        for item in sorted(self._insertions):
            before = self._markdown[cursor : item.offset].strip("\n")
            result += f"{before}\n\n{item.text}\n\n" if before else f"{item.text}\n\n"
            cursor = item.offset
        return (result + self._markdown[cursor:].strip("\n")).strip()

    def _page_blocks(self, page: int) -> list[Block]:
        return [block for block in self._blocks if block.page == page]

    def _keep_last_copies(
        self, pdf: pdfium.PdfDocument, found: Mapping[int, list[Line]], layers: TextLayers
    ) -> None:
        """Keep a repeated line once, since a signature or a document number may only be there."""
        for number, copies in found.items():
            lost = self._lost_copies(pdf[number - 1], number, copies, layers)
            if texts := [escape_plain_text(text) for text in lost if not _is_garbled(text)]:
                offset = self._page_end(number)
                self._insertions.append(_Insertion(offset, number, 8, "\n\n".join(texts)))
            if unread := [text for text in lost if _is_garbled(text)]:
                self.warnings.append(
                    f"Page {number}: a repeated header or footer could not be read, so it was "
                    f"left out: {'; '.join(unread)[:80]!r}"
                )

    def _lost_copies(
        self, page: pdfium.PdfPage, number: int, copies: Iterable[Line], layers: TextLayers
    ) -> list[str]:
        """Return the lines that a reader sees on the page and the Markdown does not have."""
        visible = join_words(layers.visible(page, number))
        body = [
            x for x in self._page_blocks(number) if x.kind in BODY_TYPES and x.start is not None
        ]
        return [
            line.text
            for line in copies
            if line in visible
            and not self._is_written(line.text)
            and not any(covers(block.bbox, line.box) for block in body)
        ]

    @cached_property
    def _letters(self) -> str:
        return _plain(_LINK_RE.sub(r"\1", self._markdown))

    def _is_restored(self, text: str, number: int) -> bool:
        """Tell whether it came back to this page in another way, such as in its header."""
        letters = _plain(text)
        return any(letters in _plain(x.text) for x in self._insertions if x.page == number)

    def _is_written(self, text: str) -> bool:
        letters = _plain(text)
        return letters in self._letters or any(
            letters in _plain(item.text) for item in self._insertions
        )

    def _warn_about_evidence(
        self,
        pdf: pdfium.PdfDocument,
        numbers: Iterable[int],
        copies: Mapping[int, list[Line]] | None,
        layers: TextLayers,
    ) -> None:
        """Report the headers and footers left out of a paper that may sign or identify it.

        Without `copies`, which come from the text layer, it looks at what MinerU read.
        """
        lost: dict[str, int] = {}
        for number in numbers:
            if copies is None:
                running = [x for x in self._page_blocks(number) if x.kind in {"header", "footer"}]
                texts = [x for block in running for x in block.texts if not self._is_written(x)]
            else:
                lines = [line for line in copies.get(number, []) if is_evidence(line.text)]
                texts = self._lost_copies(pdf[number - 1], number, lines, layers) if lines else []
            for text in filter(is_evidence, texts):
                lost.setdefault(text, number)
        if lost:
            self.warnings.append(
                f"Page {min(lost.values())}: a header or footer that may sign or identify the "
                f"document was left out: {'; '.join(lost)[:160]!r}. "
                'Use the document type "general" to keep it.'
            )

    def _restore_running_text(self, repeated: set[str], last_page: int, *, is_scan: bool) -> None:
        limit = _SAME_OCR if is_scan else _SAME_TEXT
        running = [
            block
            for block in self._blocks
            if block.texts
            and (
                block.kind in {"header", "footer"}
                or (block.kind in _ASIDE_TYPES and is_evidence(block.texts[0]))
            )
        ]
        texts = [_LINK_RE.sub(r"\1", block.texts[0]).strip() for block in running]
        for block, text in zip(running, texts, strict=True):
            # The first header may be the only place with the title, and the last footer with a
            # signature
            is_only_copy = (block.kind, block.page) in {("header", 1), ("footer", last_page)}
            others = (
                other
                for x, other in zip(running, texts, strict=True)
                if x.page != block.page
                and (
                    # The text layer of the PDF tells it better, when there is one
                    not (is_scan and (is_evidence(text) or has_amount(text)))
                    # Another signature or amount must stay, even if OCR only misread a letter
                    or (x.page > block.page and is_copy(text, other, x.page - block.page))
                )
            )
            if len(_plain(text)) < 4:
                continue
            if not is_only_copy and (
                _is_made_of(text, repeated) or any(_similar(text, x, limit) for x in others)
            ):
                continue
            if _plain(text) in _plain(self._page_text(block.page)):
                continue
            is_header = block.kind == "header"
            order = 1 if is_header else 9
            offset = self._page_start(block.page) if is_header else self._page_end(block.page)
            self._insertions.append(_Insertion(offset, block.page, order, text))

    def _recover_lines(
        self, page: pdfium.PdfPage, number: int, lines: list[Line], layers: TextLayers
    ) -> None:
        blocks = self._page_blocks(number)
        covered = [x for x in lines if any(covers(block.bbox, x.box) for block in blocks)]
        missing = [line for line in lines if line not in covered]
        # A paragraph that crosses pages belongs to the block of the previous page
        nearby = self._markdown[self._page_start(number - 1) : self._page_start(number + 1)]
        written = _plain(_LINK_RE.sub(r"\1", nearby))
        # The margin of a block can reach the line below it, which MinerU did not read
        unread = self._unread_lines(number, join_words(covered))
        missing = [*join_words(missing), *unread]
        others = [
            *self._read_lines(number, join_words(covered)),
            *self._read_lines(number - 1, join_words(layers.lines.get(number - 1, []))),
        ]
        lost = _without_copy(missing, others, written)
        new = [
            line
            for line in _new_lines(missing, written, lost)
            if line not in unread or (line in lost and not _is_garbled(line.text))
        ]
        recovered = self._recover_numbers(
            number, [line for line in join_words(covered) if line not in new], written
        )
        for cluster in _clusters(new, blocks):
            if sum(len(_plain(line.text)) for line in cluster) < 3:
                continue
            # A block that cuts a sentence leaves loose words, so only a picture makes sense
            is_cut = any(
                _is_neighbor(line.box, x.box) and not any(covers(y.box, x.box) for y in unread)
                for line in cluster
                for x in covered
            )
            if is_cut and sum(len(_plain(line.text)) for line in cluster) < _MIN_CUT_TEXT:
                continue  # Usually a loose symbol of a formula at the edge of its block
            rows = (
                []
                if is_cut
                else [escape_plain_text(row) for row in _join_sentences(_rows(cluster))]
            )
            text = "\n\n".join(rows) if rows else self._crop(page, number, union(cluster))
            self._insertions.append(_Insertion(self._anchor(number, cluster), number, 5, text))
            recovered.append(" ".join(rows) if rows else "picture")
        if recovered:
            sample = "; ".join(recovered)[:80]
            self.warnings.append(
                f"Page {number}: text missing from the MinerU result was recovered from the PDF. "
                f"Check its position: {sample!r}"
            )

    def _unread_lines(self, number: int, lines: list[Line]) -> list[Line]:
        """Return the lines in place of a block of plain text that does not have them."""
        blocks = self._page_blocks(number)
        read = self._read_lines(number, lines)
        unread = []
        for line in lines:
            around = [block for block in blocks if covers(block.bbox, line.box)]
            is_text = all(
                block.kind in BODY_TYPES
                and block.start is not None
                # Formulas and links are written in another way
                and not any(mark in text for text in block.texts for mark in _MARKUP)
                for block in around
            )
            if around and is_text and line not in read:
                unread.append(line)
        return unread

    def _read_lines(self, number: int, lines: list[Line]) -> list[Line]:
        """Return the lines that MinerU wrote, unlike those inside a figure."""
        blocks = [
            (block.bbox, _plain(_HTML_TAG_RE.sub("", " ".join(block.texts))))
            for block in self._page_blocks(number)
            if block.start is not None
        ]
        return [
            line
            for line in lines
            if any(covers(box, line.box) and _plain(line.text) in text for box, text in blocks)
        ]

    def _recover_numbers(self, number: int, covered: list[Line], written: str) -> list[str]:
        """Restore the long numbers that are inside a block of text and not in the Markdown."""
        blocks = [
            block
            for block in self._page_blocks(number)
            if block.kind in BODY_TYPES and block.kind != "table" and block.start is not None
        ]
        recovered: list[str] = []
        for line in covered:
            block = next((item for item in blocks if covers(item.bbox, line.box)), None)
            if (
                block is not None
                and _is_absent_number(line.text, written)
                and not self._is_restored(line.text, number)
            ):
                text = escape_plain_text(line.text)
                self._insertions.append(_Insertion(block.end, number, 5, text))
                recovered.append(line.text)
        return recovered

    def _check_tables(self, number: int, lines: list[Line]) -> None:
        """Restore text that a table covers on the page but does not have in its cells."""
        for block in self._page_blocks(number):
            if block.kind != "table" or not block.image or block.start is None:
                continue
            nearby = self._markdown[self._page_start(number) : self._page_start(number + 1)]
            written = _plain(_HTML_TAG_RE.sub("", nearby))
            inside = join_words([line for line in lines if covers(block.bbox, line.box)])
            lost = [
                line.text
                for line in sorted(inside, key=lambda item: item.box[1])
                if _is_absent_number(line.text, written)
                or (
                    _letter_count(line.text) >= _MIN_CUT_TEXT
                    and not _is_garbled(line.text)
                    and _is_new(line.text, written)
                    and _has_absent_word(line.text, written)
                )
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

    def _anchor(self, number: int, cluster: list[Line]) -> int:
        """Return the end of the closest block above, in the same column."""
        left, top, right, _ = union(cluster)
        first = min(cluster, key=lambda line: line.box[1])
        placed = [b for b in self._page_blocks(number) if b.start is not None]
        above = [
            block
            for block in placed
            if block.bbox[1] < top
            and (block.bbox[3] <= top + 0.01 or covers(block.bbox, first.box))
            and min(block.bbox[2], right) > max(block.bbox[0], left)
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


def _clusters(lines: list[Line], blocks: Sequence[Block]) -> list[list[Line]]:
    """Group lines that are close to each other and not separated by a block."""
    if not lines:
        return []
    height = median(line.box[3] - line.box[1] for line in lines)
    groups: list[list[Line]] = []
    for line in sorted(lines, key=lambda item: (item.box[1], item.box[0])):
        for group in groups:
            box = union(group)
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


def _rows(cluster: list[Line]) -> list[str]:
    """Return the text of each row, or nothing when only a picture would be faithful.

    That is the case of stacked text, such as a fraction, and of fonts without usable letters.
    """
    rows: list[list[Line]] = []
    for line in sorted(cluster, key=lambda item: (item.box[1] + item.box[3]) / 2):
        previous = rows[-1] if rows else []
        overlap = max((vertical_overlap(line.box, other.box) for other in previous), default=0.0)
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


def _is_absent_number(row: str, written: str) -> bool:
    """Tell whether a line has a code, or is mainly a long number, that is not written.

    MinerU can find the block of such a line and still leave it out of the text.
    """
    words = [_plain(word) for word in row.split()]
    if any(_CODE_RE.fullmatch(word) and word not in written for word in words):
        return True
    if _letter_count(row) >= _MIN_CUT_TEXT:
        return False
    return any(
        number.isdecimal() and len(number) >= _MIN_ID_DIGITS and number not in written
        for number in words
    )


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


def _without_copy(lines: list[Line], others: list[Line], written: str) -> list[Line]:
    """Return the lines whose only copies in the Markdown belong to other lines of the PDF.

    Forms and clinical cases repeat almost the same sentences, so a lost "Irritability: Maximal"
    looks written when "Severity: Maximal" and "Irritability: Minimal" are. Each line takes its own
    copy out of the text, the longest first, and a lost one finds nothing in what is left.
    """
    rest = written
    unmatched: list[Line] = []
    owners = [(line, False) for line in others] + [(line, True) for line in lines]
    for line, is_candidate in sorted(owners, key=lambda item: -len(_plain(item[0].text))):
        text = _plain(line.text)
        if len(text) < _CHUNK:
            break
        if text in rest:
            rest = rest.replace(text, _TAKEN, 1)
        elif is_candidate:
            unmatched.append(line)
    return [line for line in unmatched if _absent_share(line.text, rest) > _MIN_LOST_SHARE]


def _new_lines(lines: list[Line], written: str, without_copy: list[Line]) -> list[Line]:
    """Return the lines that are absent from the Markdown.

    A line that only resembles a sentence of a nearby page is kept when it touches a new line,
    since both belong to the same lost paragraph.
    """
    new = [line for line in lines if line in without_copy or _is_new(line.text, written)]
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
    return vertical_overlap(a, b) >= 0.6 and gap < 0.015


def _join_sentences(rows: list[str]) -> list[str]:
    """Join a row that continues the previous one."""
    joined: list[str] = []
    for row in rows:
        if joined and row[0].islower() and joined[-1][-1] not in ".;:!?":
            joined[-1] += f" {row}"
        else:
            joined.append(row)
    return joined


def _letter_count(text: str) -> int:
    return sum(char.isalpha() for char in text)


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _is_made_of(text: str, repeated: set[str]) -> bool:
    """Tell whether a header, which may have many lines, has almost only repeated ones."""
    shape = rest = shape_of(text)
    for line in sorted(repeated, key=len, reverse=True):
        rest = rest.replace(line, "")
    return len(rest) < len(shape) * _MAX_NEW_SHARE


def _similar(a: str, b: str, limit: float) -> bool:
    a, b = shape_of(a), shape_of(b)
    if not a or not b:
        return a == b
    if min(len(a), len(b)) >= 6 and (a in b or b in a):
        return True
    return SequenceMatcher(None, a, b).ratio() > limit
