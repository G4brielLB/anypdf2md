"""Removes common academic watermarks, license footers, and standalone page numbers."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pypdfium2 import PdfiumError

from anypdf2md.backends.text_layer import Line, TextLayers, is_at_edge, join_words
from anypdf2md.domain.models import Document
from anypdf2md.page_markers import (
    empty_marked_pages,
    join_page_ranges,
    marked_page,
    split_marked_pages,
)
from anypdf2md.running_copies import is_copy

_WATERMARK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^This\s+(?:CVPR|ICCV|ECCV|NeurIPS|ICML|ICLR|WACV)\s+paper\s+is\s+the\s+Open\s+Access"
        r"[\s\S]*?(?:IEEE\s+Xplore\.?|Computer\s+Vision\s+Foundation\.?)\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^Except\s+for\s+this\s+watermark,.*?available\s+on\s+IEEE\s+Xplore\.?\s*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^Authorized\s+licensed\s+use\s+limited\s+to:.*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^Downloaded\s+(?:from|on)\s+.*?(?:Restrictions\s+apply\.?|JSTOR|IEEE|ACM|Springer).*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^Institute\s+of\s+Mathematical\s+Statistics\s+is\s+collaborating\s+with\s+JSTOR.*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^See\s+discussions,\s+stats,\s+and\s+author\s+profiles\s+for\s+this\s+publication\s+at:.*$",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*(?:CvF|CVF|arXiv:\d{4}\.\d{4,5}(?:v\d+)?\s+\[[^\]]+\]\s+\d+\s+\w+\s+\d{4})\s*$",
        re.MULTILINE,
    ),
)

_PAGE_NUMBER_RE = re.compile(r"^\d{1,5}$")
_MIN_REPEATS = 3
_MAX_LENGTH = 90
_NEAR_EDGE = 0.25  # Share of the page height
_PLACES = 200  # Positions that differ by less than 1/200 of the page are the same
# Tables, lists, quotes, formulas, images, and HTML
_NOT_RUNNING_PREFIXES = ("|", "-", "*", ">", "$", "!", "<")
_DOCVORTEX_FOOTNOTE_RE = re.compile(
    r'<small><span class="docvortex-page-footnote"[^>]*>(.*?)</span></small>',
    re.IGNORECASE,
)


@dataclass(slots=True)
class _Series:
    """The copies of a line, by the position of their pages."""

    text: str
    places: dict[int, set[int]] = field(default_factory=dict)


class AcademicNoisePostProcessor:
    """Strips editorial watermarks, running headers/footers, and stray page numbers.

    With `keep_last_copy`, for documents that are not papers, a line is only a header or footer
    when the PDF prints it at the edge of the page, and its last copy stays.
    """

    def __init__(self, *, keep_last_copy: bool = False) -> None:
        self._keep_last_copy = keep_last_copy

    @property
    def name(self) -> str:
        return "academic-noise"

    def process(self, document: Document) -> Document:
        text = self._clean_text(document.markdown)
        document.markdown, continued = self._strip_running_lines(text, document.source_pdf)
        document.continued_pages |= continued

        for page in document.pages:
            if page.markdown:
                page.markdown = self._clean_text(page.markdown)
                page.char_count = len(page.markdown)

        return document

    @classmethod
    def _clean_text(cls, markdown: str) -> str:
        cleaned = markdown.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = _DOCVORTEX_FOOTNOTE_RE.sub(r"<small>\1</small>", cleaned)
        for pattern in _WATERMARK_PATTERNS:
            cleaned = pattern.sub("", cleaned)

        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    def _strip_running_lines(self, markdown: str, pdf_path: Path) -> tuple[str, set[int]]:
        """Drop headers, footers, and page numbers, then rejoin the paragraphs they interrupted.

        Also return the pages whose whole text finished a paragraph of the page before.

        Only the edges of each page are considered: the same short line in the middle of a page is
        content, such as "(VETADO)" in a law or a number in an exam.
        """
        pages = [page.strip().split("\n\n") for page in split_marked_pages(markdown)]
        if len(pages) < _MIN_REPEATS:
            return markdown, set()

        edges = [{*_edge_indexes(blocks)} for blocks in pages]
        page_number_offsets = Counter(
            int(blocks[i].strip()) - position
            for position, (blocks, indexes) in enumerate(zip(pages, edges, strict=True))
            for i in indexes
            if _PAGE_NUMBER_RE.match(blocks[i].strip())
        )

        running = self._running_blocks(pages, edges, pdf_path)
        for position, (blocks, indexes) in enumerate(zip(pages, edges, strict=True)):
            running[position] |= {
                i
                for i in indexes
                if _PAGE_NUMBER_RE.match(blocks[i].strip())
                and page_number_offsets[int(blocks[i].strip()) - position] >= 2
            }

        kept = [
            "\n\n".join(block for i, block in enumerate(blocks) if i not in dropped)
            for blocks, dropped in zip(pages, running, strict=True)
        ]
        joined = join_page_ranges(kept)
        return joined, empty_marked_pages(joined) - empty_marked_pages("\n\n".join(kept))

    def _running_blocks(
        self, pages: list[list[str]], edges: list[set[int]], pdf_path: Path
    ) -> list[set[int]]:
        """Return the blocks of each page that are copies of a header or footer."""
        numbers = [marked_page(blocks[0]) or i + 1 for i, blocks in enumerate(pages)]
        page_count = max(numbers)
        found: dict[str, list[_Series]] = {}
        for position, (blocks, indexes) in enumerate(zip(pages, edges, strict=True)):
            for index in sorted(indexes):
                if not (shape := _running_shape(blocks[index])):
                    continue
                known = found.setdefault(shape, [])
                for series in known:
                    distance = numbers[position] - numbers[max(series.places)]
                    if is_copy(
                        series.text,
                        blocks[index],
                        distance,
                        page_count,
                        strict=self._keep_last_copy,
                    ):
                        break
                else:
                    series = _Series(blocks[index])
                    known.append(series)
                series.text = blocks[index]
                series.places.setdefault(position, set()).add(index)

        minimum = max(_MIN_REPEATS, len(pages) // 4)
        repeated = [x for known in found.values() for x in known if len(x.places) >= minimum]
        printed = _edge_texts(pdf_path) if self._keep_last_copy and repeated else {}
        running: list[set[int]] = [set() for _ in pages]
        for series in repeated:
            last = max(series.places)
            for position, indexes in series.places.items():
                if self._keep_last_copy:
                    text = printed.get(numbers[position], "")
                    if position == last or _letters(pages[position][min(indexes)]) not in text:
                        continue
                running[position] |= indexes
        return running


def _edge_texts(pdf_path: Path) -> dict[int, str]:
    """Return the letters of what each page prints at its top and bottom.

    A tall logo can push a header down. It is then in the same place on most pages. Nothing is
    known about a scan.
    """
    try:
        lines = TextLayers(pdf_path).lines
    except (OSError, PdfiumError):
        return {}
    joined = {page: join_words(found) for page, found in lines.items()}
    places = Counter(place for found in joined.values() for place in {*map(_place, found)})
    return {
        page: "\n".join(
            _letters(line.text)
            for line in found
            if is_at_edge(line) or (_is_near_edge(line) and places[_place(line)] * 2 >= len(joined))
        )
        for page, found in joined.items()
    }


def _place(line: Line) -> tuple[str, int, int]:
    left, top, _, _ = line.box
    return _letters(line.text), round(left * _PLACES), round(top * _PLACES)


def _is_near_edge(line: Line) -> bool:
    return line.box[1] < _NEAR_EDGE or line.box[3] > 1 - _NEAR_EDGE


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _edge_indexes(blocks: list[str]) -> list[int]:
    """Return the first two and the last two blocks of a page, without its marker."""
    content = [i for i, block in enumerate(blocks) if not block.startswith("<!-- page:")]
    return [*content[:2], *content[-2:]]


def _running_shape(block: str) -> str:
    """Normalize a possible header or footer, or return nothing when it cannot be one."""
    text = block.strip().lstrip("#").strip()
    if "\n" in text or len(text) > _MAX_LENGTH or text.startswith(_NOT_RUNNING_PREFIXES):
        return ""
    return re.sub(r"\d+", "#", text).casefold() if any(char.isalpha() for char in text) else ""
