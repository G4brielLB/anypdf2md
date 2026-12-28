"""Pieces of a line that touch must not repeat the letters at their border."""

from __future__ import annotations

from typing import cast

import pypdfium2 as pdfium
import pytest

from anypdf2md.backends.mineru_layout import BBox
from anypdf2md.backends.text_layer import _without_shared_letters


class _Page:
    """Returns the text of the whole area, as PDFium does."""

    def __init__(self, whole: str) -> None:
        self._whole = whole

    def get_text_bounded(self, *_: float) -> str:
        return self._whole


_LEFT: BBox = (10.0, 0.0, 20.0, 10.0)
_TOUCHING: BBox = (20.0, 0.0, 60.0, 9.0)
_APART: BBox = (30.0, 0.0, 60.0, 9.0)


@pytest.mark.parametrize(
    ("right", "texts", "whole", "expected"),
    [
        (_TOUCHING, ["ffe", "fferential"], "fferential", ["ffe", "rential"]),
        (_TOUCHING, ["P. ", "P. Yadav"], "P. Yadav", ["P. ", " Yadav"]),
        (_TOUCHING, ["of", "fice"], "offfice", ["of", "fice"]),  # The PDF has both letters
        (_APART, ["ffe", "fferential"], "fferential", ["ffe", "fferential"]),
    ],
)
def test_shared_letters(right: BBox, texts: list[str], whole: str, expected: list[str]) -> None:
    page = cast(pdfium.PdfTextPage, _Page(whole))
    assert _without_shared_letters(page, [_LEFT, right], texts) == expected
