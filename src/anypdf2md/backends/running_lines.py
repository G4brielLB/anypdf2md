"""Finds the repeated lines at the edges of the pages that must be kept once.

The footer of a court document may be the only place with its signature, number, and link.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from anypdf2md.backends.text_layer import Line, TextLayers, is_at_edge, join_words, shape_of

_SIDE = 0.07  # Share of the page width where text runs along the margin
_MIN_LETTERS = 6
_COUNTER_WORDS = 2  # "Page 3 of 10" has nothing to keep
_NUMBER_RE = re.compile(r"\d+")
_WORD_RE = re.compile(r"[^\W\d_]+")
_DOI_RE = re.compile(r"\b10\.\s?\d{4,9}/\S+")
_EVIDENCE_RE = re.compile(
    r"\bsign(?:ed|ature)\b|\bassinad[oa]|\bassinatura|\bfirmad[oa]|\bsigné"
    # A date in digits with the time, as in the stamp of an electronic signature
    r"|(?<!\d)\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4},?\s(?:\w{1,3}\s)?\d{1,2}:\d{2}"
    r"|\d{12,}"
    r"|(?:\b[0-9A-F]{4,}-){2,}[0-9A-F]{4,}",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _Series:
    """Copies of a line on many pages, where only the number of the page changes."""

    page: int
    line: Line
    numbers: list[int]
    copies: int = 1

    def continues(self, page: int, numbers: list[int]) -> bool:
        return len(numbers) == len(self.numbers) and all(
            new in {old, old + page - self.page}
            for old, new in zip(self.numbers, numbers, strict=True)
        )


def is_evidence(text: str) -> bool:
    """Tell whether a header or footer may sign or identify the document.

    The running lines of papers have names, dates, and volumes, but not these.
    """
    return bool(_EVIDENCE_RE.search(_DOI_RE.sub("", text)))


def last_copies(layers: TextLayers, *, minimum: int = 2) -> dict[int, list[Line]]:
    """Return, by page, the last copy of each line that repeats at the edge of the pages.

    Lines with another date, name, or document number are not copies: a file may join many
    documents, each one with its own signature.
    """
    open_series: dict[str, list[_Series]] = {}
    for page, lines in layers.lines.items():
        for line in join_words([x for x in lines if is_at_edge(x) or _is_at_side(x)]):
            shape = shape_of(line.text)
            if len(shape) < _MIN_LETTERS:
                continue
            numbers = [int(digits) for digits in _NUMBER_RE.findall(line.text)]
            known = open_series.setdefault(shape, [])
            series = next((x for x in known if x.continues(page, numbers)), None)
            if series is None:
                known.append(_Series(page, line, numbers))
            else:
                series.page, series.line, series.numbers = page, line, numbers
                series.copies += 1
    result: dict[int, list[Line]] = {}
    for known in open_series.values():
        for series in known:
            if max(len(known), series.copies) >= minimum and not _is_counter(
                series, len(layers.lines)
            ):
                result.setdefault(series.page, []).append(series.line)
    return {page: sorted(lines, key=lambda x: x.box[1]) for page, lines in result.items()}


def _is_at_side(line: Line) -> bool:
    left, top, right, bottom = line.box
    return (right < _SIDE or left > 1 - _SIDE) and bottom - top > right - left


def _is_counter(series: _Series, page_count: int) -> bool:
    """Tell whether the line only has the number of the page, and maybe the total."""
    words = _WORD_RE.findall(series.line.text)
    return len(words) <= _COUNTER_WORDS and all(x <= page_count for x in series.numbers)
