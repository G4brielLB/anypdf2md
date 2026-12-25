"""Finds the publication year printed on the first page of a paper."""

from __future__ import annotations

import re
from pathlib import Path

import pypdfium2 as pdfium

_YEAR = r"\b((?:19|20)\d{2})\b"
# Only lines that start like a venue or a copyright notice: a year in the text may be a citation
_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^(?:\d+(?:st|nd|rd|th)\s|Proceedings\s|(?:Accepted|Published|Presented)\s(?:as|at|in)\s)"
        rf"[^\n]*?{_YEAR}",
        re.MULTILINE,
    ),
    re.compile(rf"^(?:Copyright\b|©|\(c\)\s)[^\n]*?{_YEAR}", re.MULTILINE | re.IGNORECASE),
)
# The identifier has the date of the first version; the date after it is of the current one
_ARXIV_RE = re.compile(r"^arXiv:(\d{2})(?:0[1-9]|1[0-2])\.\d{4,5}", re.MULTILINE)


def find_published_year(first_page: str) -> int | None:
    """Return the year of the venue, of the copyright, or of the arXiv identifier."""
    text = first_page.replace("\r\n", "\n")
    for pattern in _PATTERNS:
        match = pattern.search(text)
        if match:
            return int(match.group(1))
    arxiv = _ARXIV_RE.search(text)
    return 2000 + int(arxiv.group(1)) if arxiv else None


def read_first_page(pdf_path: Path) -> str:
    """Return the text of the first page, or nothing when it cannot be read."""
    try:
        with pdfium.PdfDocument(pdf_path) as pdf:
            return str(pdf[0].get_textpage().get_text_range())
    except (pdfium.PdfiumError, OSError, IndexError):
        return ""
