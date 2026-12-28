"""Finds words in a converted document, whatever their accents, case, and typography.

A PDF text varies in ways that nobody types in a search: curly quotes, dashes, words divided by a
hyphen, footnote numbers, and lost spaces. A document with hidden traps must not stop the server
either, so no pattern here can take more than linear time.
"""

from __future__ import annotations

import html
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from anypdf2md.page_markers import PageText

_CONTEXT_CHARS = 120
_MAX_COMMENT_CHARS = 300
_MIN_APPROXIMATE_CHARS = 5
_DOCUMENT_DIGITS = 8
_INLINE_TAG_RE = re.compile(
    r"</?(?:u|b|i|em|strong|s|sup|sub|span|small|mark)\s*/?>|<span [^<>]*>", re.I
)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:table|thead|tbody|tfoot|tr|td|th|caption|colgroup|col|br|hr|p|div|img|a|ul|ol|li|h[1-6]"
    r"|figure|figcaption|pre|code|details|summary|blockquote|section)(\s[^<>]*|/)?>",
    re.IGNORECASE,
)
_LINK_RE = re.compile(r"!?\[([^\[\]]*)\]\(([^()\n]*)\)")
_FOOTNOTE_RE = re.compile(r"\[\^([^\[\]\s]{1,20})\]")
_SUPERSCRIPT_RE = re.compile(r"<sup>([\s\d,;()*]{1,12})</sup>", re.IGNORECASE)
_MATH_SUPERSCRIPT_RE = re.compile(r"\$ ?\^ ?\{? ?(\d{1,3}) ?\}? ?\$")
_TABLE_RULE_RE = re.compile(r"^[ \t]*\|[|:\- \t]*$", re.MULTILINE)
_ESCAPE_RE = re.compile(r"\\([^\w\s]|_)")
_EMPHASIS_RE = re.compile(r"\*+|~~|^#{1,6}\s|(?<![^\W_])_+|_+(?![^\W_])", re.MULTILINE)
_THOUSANDS_RE = re.compile(r"(?<=\d)\.(?=\d{3}(?!\d))")
_DIGITS_RE = re.compile(r"\d+")
_DIVIDED_NUMBER_RE = re.compile(r"\d[^\w\s]+\s?\d")
_SOFT_HYPHEN_RE = re.compile("\u00ad\\s*")

_SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
# Raised digits become characters of their own, since they can be a note number or part of `m²`
_RAISED = "".join(chr(0xE000 + digit) for digit in range(10))
_TO_RAISED = dict(zip(_SUPERSCRIPTS, _RAISED, strict=True))
_TO_SUPERSCRIPT = str.maketrans("0123456789", _SUPERSCRIPTS, ",;()* \t\n")
_SAME_SIGN = str.maketrans(
    {
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u2032\u00b4`", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u201f\u2033\u00ab\u00bb", '"'),
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
    }
)
# What can be between two letters of a word, and between two words
_IN_WORD = rf"(?:[{_RAISED}]|-\s)*"
_BETWEEN_WORDS = rf"[\s|{_RAISED}]*"


@dataclass(frozen=True, slots=True)
class SearchHit:
    page: int | None
    excerpt: str
    whole_word: bool


@dataclass(frozen=True, slots=True)
class SearchResult:
    """`hits` has whole words first.

    They are `approximate` when only letters and digits were compared, which is done when nothing
    else was found. `pages_with_all_words` is only filled without any hit.
    """

    hits: list[SearchHit]
    pages_with_all_words: list[int]
    approximate: bool = False


def search(pages: Sequence[PageText], query: str) -> SearchResult:
    """Look for a phrase. Spaces are optional, because some PDFs lose them (`PAULOMACHADO`)."""
    words = normalize(query).split()
    if not words:
        return SearchResult([], [])
    texts = [f"{_without_markup(page.text)} " for page in pages]
    starts = [0]
    for text in texts:
        starts.append(starts[-1] + len(text))
    plain = "".join(texts)
    folded, positions = _fold(plain)

    def hit(first: int, last: int) -> SearchHit:
        """Describe a match, given by its first and last characters in `folded`."""
        start, end = positions[first], positions[last] + 1
        whole = not _is_word(folded, first - 1) and not _is_word(folded, last + 1)
        index = bisect_right(starts, start) - 1
        excerpt = _excerpt(plain, start, end, starts[index], max(starts[index + 1], end))
        return SearchHit(pages[index].number or None, excerpt, whole)

    pattern = re.compile(_BETWEEN_WORDS.join(_IN_WORD.join(map(_same_char, w)) for w in words))
    hits = [hit(match.start(), match.end() - 1) for match in pattern.finditer(folded)]
    approximate = not hits
    if approximate:
        hits = [hit(first, last) for first, last in _compact_matches(folded, " ".join(words))]
    if hits:
        return SearchResult(sorted(hits, key=lambda item: not item.whole_word), [], approximate)
    return SearchResult(
        [], [page.number for page in pages if page.number and _has_all(page.text, words)]
    )


def normalize(text: str) -> str:
    return _fold(_without_markup(text))[0].strip()


def _same_char(char: str) -> str:
    return f"[{char}{_RAISED[int(char)]}]" if char in "0123456789" else re.escape(char)


def _compact_matches(folded: str, query: str) -> list[tuple[int, int]]:
    """Compare only letters and digits: `123.456.789-00` is found as `12345678900`.

    When the query divides its digits, they must be divided in the same places: `1.500,00` is not
    `150.000`, and `11/1/2024` is not `1/11/2024`.
    """
    wanted = "".join(filter(str.isalnum, query))
    if len(wanted) < _MIN_APPROXIMATE_CHARS:
        return []
    kept = [index for index, char in enumerate(folded) if char.isalnum()]
    compact = "".join(folded[index] for index in kept)
    found = [
        (kept[match.start()], kept[match.end() - 1])
        for match in re.finditer(re.escape(wanted), compact)
    ]
    if not _DIVIDED_NUMBER_RE.search(query):
        return found
    groups = _digit_groups(query)
    # A long number without cents is a document, often printed without separators
    whole = "".join(groups)
    is_document = len(whole) >= _DOCUMENT_DIGITS and "," not in query
    accepted = [groups, [whole]] if is_document else [groups]
    return [
        (first, last)
        for first, last in found
        if _digit_groups(folded[first : last + 1]) in accepted
        and not (query[0].isdigit() and folded[max(first - 1, 0) : first].isdigit())
        and not (query[-1].isdigit() and folded[last + 1 : last + 2].isdigit())
    ]


def _digit_groups(text: str) -> list[str]:
    """Return the numbers of a text. The dots of thousands are optional: `8.078` is `8078`."""
    return _DIGITS_RE.findall(_THOUSANDS_RE.sub("", text))


def _has_all(text: str, words: list[str]) -> bool:
    folded = normalize(text)
    return all(word in folded for word in words)


def _without_markup(text: str) -> str:
    text = _TABLE_RULE_RE.sub(" ", _without_comments(text))
    text = _FOOTNOTE_RE.sub(lambda match: _raise(match[1]), text)
    text = _SUPERSCRIPT_RE.sub(lambda match: _raise(match[1]), text)
    text = _MATH_SUPERSCRIPT_RE.sub(lambda match: _raise(match[1]), text)
    text = _LINK_RE.sub(_link_text, text)
    text = _BLOCK_TAG_RE.sub(_space_for_tag, _INLINE_TAG_RE.sub("", text))
    text = _EMPHASIS_RE.sub("", _ESCAPE_RE.sub(r"\1", text))
    text = _SOFT_HYPHEN_RE.sub("", html.unescape(text))
    text = "".join(char for char in text if char.isascii() or unicodedata.category(char) != "Cf")
    return " ".join(text.split())


def _without_comments(text: str) -> str:
    parts: list[str] = []
    position, end = 0, -1
    start = text.find("<!--")
    while start >= 0:
        if end < start:
            end = text.find("-->", start)
            if end < 0:
                break
        if end - start <= _MAX_COMMENT_CHARS:
            parts += [text[position:start], " "]
            position = end + len("-->")
        start = text.find("<!--", max(position, start + 1))
    return "".join([*parts, text[position:]])


def _space_for_tag(match: re.Match[str]) -> str:
    """Keep words between angle brackets, such as `<a parte autora>`, which are not a tag."""
    attributes = (match[1] or "").strip(" \t\n/")
    return match[0] if attributes and "=" not in attributes else " "


def _raise(note: str) -> str:
    return note.translate(_TO_SUPERSCRIPT) if any(map(str.isdecimal, note)) else ""


def _link_text(match: re.Match[str]) -> str:
    """Keep what is in parentheses when it is a sentence, not the address of a link."""
    target = match[2].strip()
    is_address = not re.search(r"\s", target) or re.search(r"""\s["'][^"']*["']$""", target)
    return match[1] if is_address else f"{match[1]} ({target})"


def _fold(text: str) -> tuple[str, list[int]]:
    """Return the text without accents and case, and where each of its characters came from."""
    folded: list[str] = []
    positions: list[int] = []
    for position, char in enumerate(text):
        if char.isascii():
            folded.append("'" if char == "`" else char.lower())
            positions.append(position)
            continue
        raised = _TO_RAISED.get(char)
        plain_chars = raised or unicodedata.normalize("NFKD", char.translate(_SAME_SIGN)).casefold()
        for plain in plain_chars:
            if not unicodedata.combining(plain):
                folded.append(plain)
                positions.append(position)
    return "".join(folded), positions


def _is_word(text: str, index: int) -> bool:
    return 0 <= index < len(text) and text[index].isalnum()


def _excerpt(text: str, start: int, end: int, page_start: int, page_end: int) -> str:
    """Return the words around a match, without text of the pages next to it."""
    first, last = max(start - _CONTEXT_CHARS, page_start), min(end + _CONTEXT_CHARS, page_end)
    before = "..." if first > page_start else ""
    after = "..." if last < page_end else ""
    return f"{before}{text[first:start]}**{text[start:end]}**{text[end:last].rstrip()}{after}"
