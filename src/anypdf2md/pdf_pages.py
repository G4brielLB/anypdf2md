"""Small questions about the source PDF pages."""

from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

_MIN_CONTRAST = 16
_MAX_PIXELS = 5000  # Longest side: a malicious page size must not exhaust the memory


def render(page: pdfium.PdfPage, scale: float) -> Image.Image:
    """Render a page, at a lower resolution when it is huge."""
    longest = max(*page.get_size(), 1.0)
    image: Image.Image = page.render(scale=min(scale, _MAX_PIXELS / longest)).to_pil()
    return image.convert("RGB")


def contrast(image: Image.Image) -> int:
    """Return the difference between the brightest and the darkest gray."""
    levels = image.convert("L").tobytes()
    return max(levels) - min(levels)


def is_blank(page: pdfium.PdfPage) -> bool:
    """Tell whether nothing is printed on the page."""
    return contrast(render(page, 0.5)) < _MIN_CONTRAST


def is_blank_page(pdf_path: Path, page_number: int) -> bool:
    """Like `is_blank`, but answers no when the page cannot be read."""
    try:
        with pdfium.PdfDocument(pdf_path) as pdf:
            return 1 <= page_number <= len(pdf) and is_blank(pdf[page_number - 1])
    except (OSError, pdfium.PdfiumError):
        return False
