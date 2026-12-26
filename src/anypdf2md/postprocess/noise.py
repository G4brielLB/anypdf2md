"""Removes common academic watermarks, license footers, and standalone page numbers."""

from __future__ import annotations

import re
from collections import Counter

from anypdf2md.domain.models import Document
from anypdf2md.page_markers import empty_marked_pages, join_page_ranges, split_marked_pages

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
# Tables, lists, quotes, formulas, images, and HTML
_NOT_RUNNING_PREFIXES = ("|", "-", "*", ">", "$", "!", "<")
_DOCVORTEX_FOOTNOTE_RE = re.compile(
    r'<small><span class="docvortex-page-footnote"[^>]*>(.*?)</span></small>',
    re.IGNORECASE,
)


class AcademicNoisePostProcessor:
    """Strips editorial watermarks, running headers/footers, and stray page numbers."""

    @property
    def name(self) -> str:
        return "academic-noise"

    def process(self, document: Document) -> Document:
        text = self._clean_text(document.markdown)
        document.markdown, continued = self._strip_running_lines(text)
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

    @staticmethod
    def _strip_running_lines(markdown: str) -> tuple[str, set[int]]:
        """Drop headers, footers, and page numbers, then rejoin the paragraphs they interrupted.

        Also return the pages whose whole text finished a paragraph of the page before.

        Only the edges of each page are considered: the same short line in the middle of a page is
        content, such as "(VETADO)" in a law or a number in an exam.
        """
        pages = [page.strip().split("\n\n") for page in split_marked_pages(markdown)]
        if len(pages) < _MIN_REPEATS:
            return markdown, set()

        edges = [{*_edge_indexes(blocks)} for blocks in pages]
        counts = Counter(
            shape
            for blocks, indexes in zip(pages, edges, strict=True)
            for shape in {_running_shape(blocks[i]) for i in indexes}
        )
        page_number_offsets = Counter(
            int(blocks[i].strip()) - position
            for position, (blocks, indexes) in enumerate(zip(pages, edges, strict=True))
            for i in indexes
            if _PAGE_NUMBER_RE.match(blocks[i].strip())
        )

        def _is_running(text: str, position: int) -> bool:
            if _PAGE_NUMBER_RE.match(text.strip()):
                return page_number_offsets[int(text.strip()) - position] >= 2
            shape = _running_shape(text)
            return bool(shape) and counts[shape] >= max(_MIN_REPEATS, len(pages) // 4)

        kept = [
            "\n\n".join(
                block
                for i, block in enumerate(blocks)
                if i not in indexes or not _is_running(block, position)
            )
            for position, (blocks, indexes) in enumerate(zip(pages, edges, strict=True))
        ]
        joined = join_page_ranges(kept)
        return joined, empty_marked_pages(joined) - empty_marked_pages("\n\n".join(kept))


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
