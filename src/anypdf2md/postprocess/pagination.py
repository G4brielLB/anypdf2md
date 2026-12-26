"""Splits document-level Markdown into pages, exactly when possible and estimated otherwise."""

from __future__ import annotations

import re
from pathlib import Path

from pypdf import PdfReader

from anypdf2md.domain.models import Document, Page
from anypdf2md.page_markers import false_marker_pages, insert_page_markers, split_page_markers
from anypdf2md.text_patterns import MATH_RE

_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]{3,}")
_TABLE_HINT_RE = re.compile(r"<table\b|^\|[-:\s|]+\|$", re.IGNORECASE | re.MULTILINE)
_FIGURE_HINT_RE = re.compile(r"!\[[^\]]*\]\(figures/[^)]+\)")
_SAMPLE_WORDS = 4
_MIN_SAMPLES = 2


class PageAlignmentPostProcessor:
    """Populates per-page Markdown slices and page numbers for sections, tables, and figures.

    Page markers written by the backend are exact and take precedence. Without them, the opening
    words of each PDF page are searched in the Markdown, which is good enough for quality checks
    and `--review` but not for citing pages.
    """

    @property
    def name(self) -> str:
        return "page-alignment"

    def process(self, document: Document) -> Document:
        if not document.markdown.strip():
            return document

        pdf_page_texts = self._read_pdf_page_texts(document.source_pdf)
        page_count = len(pdf_page_texts) if pdf_page_texts else max(document.page_count, 1)

        known_count = len(pdf_page_texts) or None
        document.warnings += [
            f"Page {number}: the PDF prints a line that looks like a page marker, so page numbers "
            "near it can be wrong."
            for number in false_marker_pages(document.markdown, known_count)
        ]
        clean, exact_pages, page_starts = split_page_markers(document.markdown, known_count)
        if exact_pages:
            document.continued_pages |= _continued_pages(exact_pages, pdf_page_texts)
            document.markdown = clean
            document.page_starts = page_starts
            document.pages = [
                self._build_page(number, exact_pages.get(number, ""))
                for number in range(1, max(page_count, *exact_pages) + 1)
            ]
            self._assign_element_page_numbers(document)
            return document

        needs_alignment = len(document.pages) != page_count or (
            page_count > 1 and sum(1 for p in document.pages if p.markdown.strip()) <= 1
        )
        if needs_alignment:
            slices = self._split_markdown_by_pages(document.markdown, pdf_page_texts, page_count)
            document.pages = [
                self._build_page(idx, slice_md) for idx, slice_md in enumerate(slices, start=1)
            ]
        else:
            for page in document.pages:
                self._refresh_page_flags(page)

        self._assign_element_page_numbers(document)
        return document

    @staticmethod
    def _read_pdf_page_texts(pdf_path: Path) -> list[str]:
        if not pdf_path.is_file():
            return []
        try:
            reader = PdfReader(str(pdf_path))
            return [page.extract_text() or "" for page in reader.pages]
        except Exception:
            return []

    @classmethod
    def _split_markdown_by_pages(
        cls,
        markdown: str,
        pdf_page_texts: list[str],
        page_count: int,
    ) -> list[str]:
        if page_count <= 1:
            return [markdown]

        total_len = len(markdown)
        # Map known start offsets for each page index (0-based)
        anchors: dict[int, int] = {0: 0}
        cursor = 0
        lower_md = markdown.lower()

        for page_idx in range(1, page_count):
            raw_text = pdf_page_texts[page_idx] if page_idx < len(pdf_page_texts) else ""
            pos = cls._find_page_anchor(lower_md, raw_text, start_pos=cursor)
            if pos is not None and pos > cursor:
                anchors[page_idx] = pos
                cursor = pos

        # Interpolate any missing page boundaries (e.g., scanned pages without text layer)
        boundaries = [0] * (page_count + 1)
        boundaries[page_count] = total_len
        known_indices = sorted(anchors.keys())
        for idx in known_indices:
            boundaries[idx] = anchors[idx]

        for pos_in_known, start_idx in enumerate(known_indices):
            next_idx = (
                known_indices[pos_in_known + 1]
                if pos_in_known + 1 < len(known_indices)
                else page_count
            )
            gap = next_idx - start_idx
            if gap > 1:
                span = boundaries[next_idx] - boundaries[start_idx]
                for step in range(1, gap):
                    boundaries[start_idx + step] = boundaries[start_idx] + (span * step) // gap

        # Snap interior boundaries to nearest paragraph break when close
        for idx in range(1, page_count):
            b = boundaries[idx]
            prev_break = markdown.rfind("\n\n", max(boundaries[idx - 1], b - 200), b + 1)
            if prev_break > boundaries[idx - 1]:
                boundaries[idx] = prev_break + 2

        return [markdown[boundaries[i] : boundaries[i + 1]].strip() for i in range(page_count)]

    @staticmethod
    def _find_page_anchor(lower_md: str, page_text: str, *, start_pos: int) -> int | None:
        words = _WORD_RE.findall(page_text.lower())
        if len(words) < 4:
            return None

        # Try 4-word and 3-word windows from the opening of the PDF page (skipping headers)
        for offset in (0, 2, 4, 8, 12, 18):
            if offset + 4 > len(words):
                break
            window = words[offset : offset + 4]
            pattern = r"\b" + r"\W{1,25}".join(re.escape(w) for w in window) + r"\b"
            match = re.search(pattern, lower_md[start_pos:])
            if match:
                return start_pos + match.start()
        return None

    @classmethod
    def _build_page(cls, page_number: int, markdown: str) -> Page:
        page = Page(page_number=page_number, markdown=markdown)
        cls._refresh_page_flags(page)
        return page

    @staticmethod
    def _refresh_page_flags(page: Page) -> None:
        md = page.markdown.strip()
        page.char_count = len(md)
        page.has_tables = bool(_TABLE_HINT_RE.search(md))
        page.has_figures = bool(_FIGURE_HINT_RE.search(md))
        page.has_equations = bool(MATH_RE.search(md))
        if page.char_count < 80:
            page.confidence = min(page.confidence, 0.35)

    @staticmethod
    def _assign_element_page_numbers(document: Document) -> None:
        if not document.pages:
            return

        def _locate(needle: str, fallback: int = 1) -> int:
            probe = needle.strip()
            if not probe:
                return fallback
            for page in document.pages:
                if probe in page.markdown:
                    return page.page_number
            return fallback

        for sec in document.sections:
            sec.page_number = _locate(sec.title, fallback=sec.page_number)

        for fig in document.figures:
            fig.page_number = _locate(f"figures/{fig.filename}", fallback=fig.page_number)

        for tbl in document.tables:
            probe = (tbl.html or tbl.markdown).strip()[:120]
            tbl.page_number = _locate(probe, fallback=tbl.page_number)


def _continued_pages(pages: dict[int, str], pdf_page_texts: list[str]) -> set[int]:
    """Find pages whose text the converter joined to a paragraph of the page before."""
    continued: set[int] = set()
    previous = ""
    for number, raw_text in enumerate(pdf_page_texts, start=1):
        if number in pages:
            previous = " ".join(_WORD_RE.findall(pages[number].lower()))
            continue
        words = _WORD_RE.findall(raw_text.lower())
        samples = [
            " ".join(words[start : start + _SAMPLE_WORDS])
            for start in range(0, len(words) - _SAMPLE_WORDS + 1, _SAMPLE_WORDS)
        ]
        found = sum(sample in previous for sample in samples)
        # Headers, footers, and divided words are different
        if len(samples) >= _MIN_SAMPLES and found * 2 >= len(samples):
            continued.add(number)
    return continued


class PageMarkerPostProcessor:
    """Writes the page markers in the final Markdown. Must run after everything that reads it."""

    @property
    def name(self) -> str:
        return "page-markers"

    def process(self, document: Document) -> Document:
        document.markdown = insert_page_markers(document.markdown, document.page_starts)
        document.page_starts = {}
        return document
