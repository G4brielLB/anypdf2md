"""Finds the repeated lines at the edges of the pages that must be kept once.

The footer of a court document may be the only place with its signature, number, and link.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from anypdf2md.backends.text_layer import Line, TextLayers, is_at_edge, join_words, shape_of
from anypdf2md.running_copies import copy_key, is_copy, is_only_counter

_SIDE = 0.07  # Share of the page width where text runs along the margin
_MIN_LETTERS = 6
_MIN_DIGITS = 6  # A date or the number of a document says enough without any word
_DOI_RE = re.compile(r"\b10\.\s?\d{4,9}/\S+")
_EVIDENCE_RE = re.compile(
    r"\bsign(?:ed|ature)\b|\bassinad[oa]|\bassinatura|\bfirmad[oa]|\bsigné"
    # A date in digits with the time, as in the stamp of an electronic signature
    r"|(?<!\d)\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4},?\s(?:\w{1,3}\s)?\d{1,2}:\d{2}"
    r"|\d{12,}"
    # The number of a lawsuit in Brazil
    r"|\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}"
    r"|(?:\b[0-9A-F]{4,}-){2,}[0-9A-F]{4,}",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _Series:
    """Copies of a line on many pages, where only the number of the page changes."""

    page: int
    line: Line
    copies: int = 1

    def continues(self, page: int, line: Line) -> bool:
        return is_copy(self.line.text, line.text, page - self.page)


def is_evidence(text: str) -> bool:
    """Tell whether a header or footer may sign or identify the document.

    The running lines of papers have names, dates, and volumes, but not these.
    """
    return bool(_EVIDENCE_RE.search(_DOI_RE.sub("", text)))


def last_copies(layers: TextLayers, *, minimum: int = 2) -> dict[int, list[Line]]:
    """Return, by page, the last copy of each line that repeats at the edge of the pages.

    Lines with another date, name, or document number are not copies: a file may join many
    documents, each one with its own signature. A line that may sign or identify the document is
    returned even when it is printed once.
    """
    page_count = len(layers.lines)
    open_series: dict[tuple[str, str], list[_Series]] = {}
    changes: dict[str, set[str]] = {}  # The same words with other numbers
    for page, lines in layers.lines.items():
        for line in join_words([x for x in lines if is_at_edge(x) or _is_at_side(x)]):
            shape = shape_of(line.text)
            if len(shape) < _MIN_LETTERS and sum(map(str.isdecimal, line.text)) < _MIN_DIGITS:
                continue
            changes.setdefault(shape, set()).add(copy_key(line.text))
            known = open_series.setdefault((shape, copy_key(line.text)), [])
            series = next((x for x in known if x.continues(page, line)), None)
            if series is None:
                known.append(_Series(page, line))
            else:
                series.page, series.line = page, line
                series.copies += 1
    result: dict[int, list[Line]] = {}
    for (shape, _), known in open_series.items():
        variants = max(len(known), len(changes[shape]))
        for series in known:
            text = series.line.text
            is_kept = max(variants, series.copies) >= minimum or is_evidence(text)
            if is_kept and not is_only_counter(text, page_count):
                result.setdefault(series.page, []).append(series.line)
    return {page: sorted(lines, key=lambda x: x.box[1]) for page, lines in result.items()}


def _is_at_side(line: Line) -> bool:
    left, top, right, bottom = line.box
    return (right < _SIDE or left > 1 - _SIDE) and bottom - top > right - left
