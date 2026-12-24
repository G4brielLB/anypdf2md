"""Small questions about the source PDF pages."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium

_MIN_CONTRAST = 16


def is_blank(page: pdfium.PdfPage) -> bool:
    """Tell whether nothing is printed on the page."""
    darkest, brightest = page.render(scale=0.5).to_pil().convert("L").getextrema()
    return bool(brightest - darkest < _MIN_CONTRAST)


def is_blank_page(pdf_path: Path, page_number: int) -> bool:
    """Like `is_blank`, but answers no when the page cannot be read."""
    try:
        with pdfium.PdfDocument(pdf_path) as pdf:
            return 1 <= page_number <= len(pdf) and is_blank(pdf[page_number - 1])
    except (OSError, pdfium.PdfiumError):
        return False
