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
_ITEM_BEFORE_RE = re.compile(r"(?:\bn[.º°o]+|\bno\.|#|\$)\s*\Z", re.IGNORECASE)
_TOTAL_AFTER_RE = re.compile(r"\s*(?:/|de\b|of\b|von\b)\s*(\d+)\s*\W*\Z", re.IGNORECASE)
_MONTH = (
    r"(?:jan|feb|fev|mar|apr|abr|may|mai|jun|jul|aug|ago|sep|set|oct|out|nov|dec|dez)[^\W\d_]*\b"
)
_MONTH_AFTER_RE = re.compile(rf"(?:st|nd|rd|th|º|°)?[\s,]*(?:de\s+|of\s+)?{_MONTH}", re.IGNORECASE)
_MONTH_BEFORE_RE = re.compile(rf"\b{_MONTH}\.?\s*\Z", re.IGNORECASE)
_SEPARATORS = ".,/:-\u2013"
_MIN_WORDS = 3  # "Annex 1" and "Annex 2" are titles, not the same header
_SHORT_NUMBER = 5


def is_copy(old: str, new: str, distance: int, page_count: int, *, strict: bool = True) -> bool:
    """Compare two lines with the same words, `distance` pages apart.

    Without `strict`, any short number that stands alone may change, as in the headers of papers.
    """
    before, after = list(_NUMBER_RE.finditer(old)), list(_NUMBER_RE.finditer(new))
    if len(before) != len(after):
        return False
    without_label = 0
    for a, b in zip(before, after, strict=True):
        if a[0] == b[0]:
            continue
        if not strict and _is_short(old, a) and _is_short(new, b):
            continue
        if len(a[0]) > _SHORT_NUMBER or int(b[0]) - int(a[0]) != distance:
            return False
        if _has_label(old, a) and _has_label(new, b):
            continue
        without_label += 1
        if without_label > 1 or not (
            _may_be_page(old, a, page_count) and _may_be_page(new, b, page_count)
        ):
            return False
    return True


def is_only_counter(text: str, page_count: int) -> bool:
    """Tell whether the line only has the number of the page, and maybe the total."""
    return all(_LABEL_WORD_RE.fullmatch(word) for word in _WORD_RE.findall(text)) and all(
        int(number) <= page_count for number in _NUMBER_RE.findall(text)
    )


def _has_label(text: str, number: re.Match[str]) -> bool:
    return bool(_LABEL_BEFORE_RE.search(text[: number.start()]))


def _is_short(text: str, number: re.Match[str]) -> bool:
    return len(number[0]) <= _SHORT_NUMBER and not (
        _is_joined(text, number) or _is_day(text, number)
    )


def _may_be_page(text: str, number: re.Match[str], page_count: int) -> bool:
    """Tell whether a number without a label is where the page number usually is."""
    if int(number[0]) > page_count or len(_WORD_RE.findall(text)) < _MIN_WORDS:
        return False
    before, after = text[: number.start()], text[number.end() :]
    if _ITEM_BEFORE_RE.search(before) or _is_day(text, number):
        return False
    if total := _TOTAL_AFTER_RE.match(after):
        # "3/10" can also be a date
        return not _is_joined(before, None) and int(total[1]) == page_count
    is_at_end = not re.search(r"\w", before) or not re.search(r"\w", after)
    return is_at_end and not _is_joined(text, number)


def _is_day(text: str, number: re.Match[str]) -> bool:
    return bool(
        _MONTH_AFTER_RE.match(text[number.end() :])
        or _MONTH_BEFORE_RE.search(text[: number.start()])
    )


def _is_joined(text: str, number: re.Match[str] | None) -> bool:
    """Tell whether the number is a piece of something longer, such as a date or an amount."""
    before = text if number is None else text[: number.start()]
    after = "" if number is None else text[number.end() :]
    return bool(
        re.search(rf"(?:[^\W_]|\d\s?[{re.escape(_SEPARATORS)}])\Z", before)
        or re.match(rf"[^\W_]|[{re.escape(_SEPARATORS)}]\s?\d", after)
    )
