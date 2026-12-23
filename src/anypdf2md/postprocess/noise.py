"""Removes common academic watermarks, license footers, and standalone page numbers."""

from __future__ import annotations

import re
from collections import Counter

from anypdf2md.domain.models import Document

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

_STANDALONE_PAGE_NUM_RE = re.compile(
    r"^\s*(?:[-\u2013\u2014]\s*)?\d{1,5}(?:\s*[-\u2013\u2014])?\s*$"
)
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
        text = self._strip_repeated_running_lines(text, page_count=document.page_count)
        document.markdown = text

        for page in document.pages:
            if page.markdown:
                page.markdown = self._clean_text(page.markdown)
                page.char_count = len(page.markdown)

        return document

    @classmethod
    def _clean_text(cls, markdown: str) -> str:
        cleaned = markdown.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = _DOCVORTEX_FOOTNOTE_RE.sub(r"*\1*", cleaned)
        for pattern in _WATERMARK_PATTERNS:
            cleaned = pattern.sub("", cleaned)

        kept_lines: list[str] = []
        in_table_or_math = False
        for line in cleaned.splitlines():
            stripped = line.strip()
            if stripped.startswith("$$"):
                in_table_or_math = not in_table_or_math
                kept_lines.append(line)
                continue
            if not in_table_or_math and _STANDALONE_PAGE_NUM_RE.match(stripped):
                continue
            kept_lines.append(line)

        result = "\n".join(kept_lines)
        result = re.sub(r"\n{3,}", "\n\n", result)
        return result.strip()

    @staticmethod
    def _strip_repeated_running_lines(markdown: str, *, page_count: int) -> str:
        """Drop short non-heading lines repeated identically across many pages (headers/footers)."""
        if page_count < 4:
            return markdown

        threshold = max(3, page_count // 2)
        paragraphs = markdown.split("\n\n")
        counts: Counter[str] = Counter()
        for para in paragraphs:
            candidate = para.strip()
            if (
                candidate
                and "\n" not in candidate
                and len(candidate) <= 90
                and not candidate.startswith(("#", "|", "-", "*", ">", "$", "!", "<"))
            ):
                counts[candidate] += 1

        repeated = {line for line, count in counts.items() if count >= threshold}
        if not repeated:
            return markdown

        filtered = [p for p in paragraphs if p.strip() not in repeated]
        return re.sub(r"\n{3,}", "\n\n", "\n\n".join(filtered)).strip()
