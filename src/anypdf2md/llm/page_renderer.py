"""Renders selected PDF pages as PNG images locally using pypdfium2 and Pillow."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium


class PdfPageImageRenderer:
    """Renders individual PDF pages (1-indexed) into size-bounded PNG bytes."""

    def __init__(self, *, max_dim: int = 1400, render_scale: float = 2.0) -> None:
        self._max_dim = max_dim
        self._render_scale = render_scale

    def render_page_png(self, pdf_path: Path, page_number: int) -> bytes:
        """Render 1-indexed `page_number` of `pdf_path` as PNG bytes."""
        pdf: Any = pdfium.PdfDocument(str(pdf_path))
        try:
            idx = page_number - 1
            if idx < 0 or idx >= len(pdf):
                raise IndexError(f"Page {page_number} out of range (1..{len(pdf)}).")
            page = pdf[idx]
            bitmap = page.render(scale=self._render_scale)
            pil_image = bitmap.to_pil()
            width, height = pil_image.size
            largest = max(width, height)
            if largest > self._max_dim:
                ratio = self._max_dim / float(largest)
                new_size = (max(1, int(width * ratio)), max(1, int(height * ratio)))
                pil_image = pil_image.resize(new_size)
            buf = io.BytesIO()
            pil_image.save(buf, format="PNG", optimize=True)
            return buf.getvalue()
        finally:
            pdf.close()
