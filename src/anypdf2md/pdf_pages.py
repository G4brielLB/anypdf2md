"""Small questions about the source PDF pages."""

from __future__ import annotations

import ctypes
from collections.abc import Iterable
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image

_MIN_CONTRAST = 16
_TYPED_FIELDS = frozenset(
    {
        pdfium_c.FPDF_FORMFIELD_TEXTFIELD,
        pdfium_c.FPDF_FORMFIELD_COMBOBOX,
        pdfium_c.FPDF_FORMFIELD_LISTBOX,
    }
)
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


def filled_fields(pdf_path: Path, page_numbers: Iterable[int]) -> dict[int, list[str]]:
    """Return, by page, what was typed or chosen in the fields of a form."""
    found: dict[int, list[str]] = {}
    try:
        with pdfium.PdfDocument(pdf_path) as pdf:
            pdf.init_forms()
            if pdf.formenv is None:
                return {}
            for number in page_numbers:
                if values := _field_values(pdf[number - 1], pdf.formenv.raw):
                    found[number] = values
    except (OSError, pdfium.PdfiumError):
        return {}
    return found


def _field_values(page: pdfium.PdfPage, form: object) -> list[str]:
    values: list[str] = []
    for index in range(pdfium_c.FPDFPage_GetAnnotCount(page.raw)):
        annotation = pdfium_c.FPDFPage_GetAnnot(page.raw, index)
        if not annotation:
            continue
        try:
            if pdfium_c.FPDFAnnot_GetFormFieldType(form, annotation) not in _TYPED_FIELDS:
                continue
            size = pdfium_c.FPDFAnnot_GetFormFieldValue(form, annotation, None, 0)
            buffer = ctypes.create_string_buffer(max(size, 2))
            target = ctypes.cast(buffer, ctypes.POINTER(pdfium_c.FPDF_WCHAR))
            pdfium_c.FPDFAnnot_GetFormFieldValue(form, annotation, target, size)
            value = " ".join(buffer.raw.decode("utf-16-le", "replace").strip("\0").split())
            if value:
                values.append(value)
        finally:
            pdfium_c.FPDFPage_CloseAnnot(annotation)
    return values
