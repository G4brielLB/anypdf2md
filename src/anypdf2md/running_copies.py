"""Tells whether two headers or footers are copies, which only differ in the number of the page.

A date, an amount, or the number of a document also changes from page to page, as in a file with
many receipts or signatures. Taking such a line for a copy would lose it without a trace.
"""

from __future__ import annotations

import re

_NUMBER_RE = re.compile(r"\d+")
_WORD_RE = re.compile(r"[^\W\d_]+")
_LABEL = (
    r"(?:p|pp|pg|pgs|pag|pág|págs|page|pages|página|páginas|pagina|fl|fls|folha|folhas|folio|foja"
    r"|hoja|seite|blatt)"
)
_LABEL_BEFORE_RE = re.compile(rf"(?<![^\W\d_]){_LABEL}\b[.:]?\s*(?:n[.º°]+\s*)?\Z", re.IGNORECASE)
_LABEL_WORD_RE = re.compile(rf"{_LABEL}|de|of|von|n|nº", re.IGNORECASE)
_MONTH = (
    r"(?:jan|feb|fev|mar|apr|abr|may|mai|jun|jul|aug|ago|sep|set|oct|out|nov|dec|dez)[^\W\d_]*\b"
)
_MONTH_AFTER_RE = re.compile(rf"(?:st|nd|rd|th|º|°)?[\s,]*(?:de\s+|of\s+)?{_MONTH}", re.IGNORECASE)
_MONTH_BEFORE_RE = re.compile(rf"\b{_MONTH}\.?\s*\Z", re.IGNORECASE)
_JOINED_BEFORE_RE = re.compile(r"(?:[^\W_]|\d\s?[.,/:\-\u2013])\Z")
_JOINED_AFTER_RE = re.compile(r"[^\W_]|[.,/:\-\u2013]\s?\d")
_AMOUNT_RE = re.compile(r"[$€£]\s?\d|\d,\d{2}(?!\d)")
_MAX_PAGE_DIGITS = 5
_NEARBY = 24  # Characters around a number that tell what it is


def copy_key(text: str, *, strict: bool = True) -> str:
    """Return what must be equal in two copies: everything but the numbers that may change."""
    numbered = _NUMBER_RE.sub(
        lambda x: " # " if _may_change(text, x, strict) else f" {x[0]} ", text
    )
    return re.sub(r"[^\w#]+|_+", " ", numbered.lstrip("# ")).strip().casefold()


def is_copy(old: str, new: str, distance: int, *, strict: bool = True) -> bool:
    """Compare two lines that are `distance` pages apart.

    Only a number with a label, such as "Page 3" or "fls. 12", is taken for the number of the
    page: "Installment 3/6" and "Witness 3" also grow when each page has one. Without `strict`,
    any short number that stands alone may change, as in the headers of papers.
    """
    if copy_key(old, strict=strict) != copy_key(new, strict=strict):
        return False
    return not strict or all(
        b - a in {0, distance} for a, b in zip(_page_numbers(old), _page_numbers(new), strict=True)
    )


def has_amount(text: str) -> bool:
    return bool(_AMOUNT_RE.search(text))


def is_only_counter(text: str, page_count: int) -> bool:
    """Tell whether the line only has the number of the page, and maybe the total."""
    return all(_LABEL_WORD_RE.fullmatch(word) for word in _WORD_RE.findall(text)) and all(
        len(number) <= _MAX_PAGE_DIGITS and int(number) <= page_count
        for number in _NUMBER_RE.findall(text)
    )


def _page_numbers(text: str) -> list[int]:
    return [int(x[0]) for x in _NUMBER_RE.finditer(text) if _may_change(text, x, strict=True)]


def _may_change(text: str, number: re.Match[str], strict: bool) -> bool:
    if len(number[0]) > _MAX_PAGE_DIGITS:
        return False
    before = text[max(number.start() - _NEARBY, 0) : number.start()]
    after = text[number.end() : number.end() + _NEARBY]
    if _LABEL_BEFORE_RE.search(before):
        return True
    return not strict and not (
        _JOINED_BEFORE_RE.search(before)
        or _JOINED_AFTER_RE.match(after)
        or _MONTH_BEFORE_RE.search(before)
        or _MONTH_AFTER_RE.match(after)
    )
