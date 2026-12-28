"""Small questions about the source PDF pages."""

from __future__ import annotations

import ctypes
import re
from collections.abc import Iterable
from dataclasses import dataclass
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
_STAMP_TYPES = frozenset({pdfium_c.FPDF_ANNOT_STAMP, pdfium_c.FPDF_ANNOT_FREETEXT})
_UNSEEN = pdfium_c.FPDF_ANNOT_FLAG_HIDDEN | pdfium_c.FPDF_ANNOT_FLAG_NOVIEW
_LINE_HYPHEN_RE = re.compile(r"[\ufffe\x02]\s*")  # How PDFium writes a hyphen that ends a line
_MAX_PIXELS = 5000  # Longest side: a malicious page size must not exhaust the memory


@dataclass(frozen=True, slots=True)
class Stamp:
    """A digital signature, stamp, or text box that lies over the page, outside its own text.

    The text is empty when it is a picture or prints nothing.
    """

    text: str
    is_signature: bool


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


def stamps(pdf_path: Path, page_numbers: Iterable[int]) -> dict[int, list[Stamp]]:
    """Return, by page, the signatures and stamps, which the text layer does not have."""
    found: dict[int, list[Stamp]] = {}
    try:
        # The pages are changed in memory only, so no other code can share this document
        with pdfium.PdfDocument(pdf_path) as pdf:
            pdf.init_forms()
            form = pdf.formenv.raw if pdf.formenv is not None else None
            for number in page_numbers:
                try:
                    if items := _page_stamps(pdf, number - 1, form):
                        found[number] = items
                except pdfium.PdfiumError:
                    continue
    except (OSError, pdfium.PdfiumError):
        return found
    return found


def _page_stamps(pdf: pdfium.PdfDocument, index: int, form: object | None) -> list[Stamp]:
    page = pdf[index]
    places: list[tuple[tuple[float, float, float, float], bool]] = []
    others: list[int] = []
    for position in range(pdfium_c.FPDFPage_GetAnnotCount(page.raw)):
        annotation = pdfium_c.FPDFPage_GetAnnot(page.raw, position)
        if not annotation:
            continue
        try:
            is_signature = _is_signature(annotation, form)
            is_stamp = pdfium_c.FPDFAnnot_GetSubtype(annotation) in _STAMP_TYPES
            is_seen = not pdfium_c.FPDFAnnot_GetFlags(annotation) & _UNSEEN
            if is_signature or (is_stamp and is_seen):
                places.append((_place(annotation), is_signature))
            if not (is_signature or is_stamp):
                others.append(position)
        finally:
            pdfium_c.FPDFPage_CloseAnnot(annotation)
    if not places:
        return []
    _keep_only_annotations(page, others)
    # PDFium only reads the text of an annotation after drawing it on the page
    pdfium_c.FPDFPage_Flatten(page.raw, pdfium_c.FLAT_NORMALDISPLAY)
    text_page = pdf[index].get_textpage()
    return [Stamp(_text_in(text_page, place), signature) for place, signature in places]


def _is_signature(annotation: object, form: object | None) -> bool:
    """Tell whether it is a signature field that was signed."""
    return (
        form is not None
        and pdfium_c.FPDFAnnot_GetFormFieldType(form, annotation)
        == pdfium_c.FPDF_FORMFIELD_SIGNATURE
        and bool(pdfium_c.FPDFAnnot_HasKey(annotation, b"V"))
    )


def _place(annotation: object) -> tuple[float, float, float, float]:
    """Return left, bottom, right, and top."""
    rect = pdfium_c.FS_RECTF()
    if not pdfium_c.FPDFAnnot_GetRect(annotation, rect):
        return (0.0, 0.0, 0.0, 0.0)
    return (
        min(rect.left, rect.right),
        min(rect.bottom, rect.top),
        max(rect.left, rect.right),
        max(rect.bottom, rect.top),
    )


def _keep_only_annotations(page: pdfium.PdfPage, others: Iterable[int]) -> None:
    for position in reversed(list(others)):
        pdfium_c.FPDFPage_RemoveAnnot(page.raw, position)
    for position in reversed(range(pdfium_c.FPDFPage_CountObjects(page.raw))):
        item = pdfium_c.FPDFPage_GetObject(page.raw, position)
        if pdfium_c.FPDFPage_RemoveObject(page.raw, item):
            pdfium_c.FPDFPageObj_Destroy(item)
    pdfium_c.FPDFPage_GenerateContent(page.raw)


def _text_in(text_page: pdfium.PdfTextPage, place: tuple[float, float, float, float]) -> str:
    left, bottom, right, top = place
    if right <= left or top <= bottom:
        return ""
    text = str(text_page.get_text_bounded(left, bottom, right, top))
    return " ".join(_LINE_HYPHEN_RE.sub("-", text).split())
