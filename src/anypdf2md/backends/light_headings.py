"""Repairs the headings that MinerU's "flash" tier writes.

Without a model, this tier takes many lines of bold or indented text for headings, and leaves some
numbered headings as text. Only clear cases are changed, and the words are always kept.
"""

from __future__ import annotations

import re
from collections import Counter

_HEADING_RE = re.compile(r"(#{1,6}) +(?=\S)")
_TAG_RE = re.compile(r"<[^>]+>")
_BOLD_RE = re.compile(r"\*\*[^*]+\*\*|<strong>(?:(?!</strong>).)+</strong>")
_BOLD_MARK_RE = re.compile(r"\*\*|</?(?:strong|u)>")
_NUMBER_RE = re.compile(r"(?:\d{1,2}(?:\.\d{1,2})*[.)]?|[IVXLC]+[.)]|[a-z][.)]) ")
_OPEN_QUOTE_RE = re.compile(r"[“\"](?![^”\"]*[”\"])|[“\"]?\(")
_GOES_ON = (",", ";")
_CUT_WORD_RE = re.compile(r"[^\W\d_]-\Z")
_ENDS_SENTENCE_RE = re.compile(r"[.:][”\"]?\Z")
_MAX_TITLE_WORDS = 4  # Of a title that ends like a sentence, such as "Conclusion."
_MAX_NUMBERED_WORDS = 10
_MAX_WORDS = 16  # A longer numbered line may be a sentence cut by the end of the line
_MAX_LENGTH = 200


def repair_headings(markdown: str) -> str:
    """Unmark the headings that are pieces of sentences, and mark the numbered ones left out."""
    blocks = markdown.split("\n\n")
    votes: Counter[str] = Counter()
    for block in blocks:
        votes[plain_text(block)] += -1 if _HEADING_RE.match(block) else 1
    # The header of a page is text on most of the pages, and a heading on a few
    blocks = [
        _unmark(block) if _is_sentence(block) or votes[plain_text(block)] > 0 else block
        for block in blocks
    ]
    found = [_is_numbered_title(block) for block in blocks]
    for index, block in enumerate(blocks):
        # Titles in sequence are the items of a list, such as the parties of a lawsuit
        alone = not any(found[max(index - 1, 0) : index]) and not any(found[index + 1 : index + 2])
        if found[index] and alone:
            blocks[index] = f"## {_BOLD_MARK_RE.sub('', block)}"
    return "\n\n".join(blocks)


def plain_text(block: str) -> str:
    """Return the words of a paragraph or heading, without marks."""
    return _TAG_RE.sub("", _HEADING_RE.sub("", block, count=1)).replace("*", "").strip()


def is_upper(text: str) -> bool:
    """Tell whether the text has only capital letters, ignoring what is not a letter."""
    return text.upper() == text and text.lower() != text


def _unmark(block: str) -> str:
    return _HEADING_RE.sub("", block, count=1)


def _is_sentence(block: str) -> bool:
    mark = _HEADING_RE.match(block)
    if not mark or mark[1] == "#":  # The title of the document may be anything
        return False
    text = plain_text(block)
    number = _NUMBER_RE.match(text)
    title = text[number.end() :] if number else text
    if title[:1].islower() or _OPEN_QUOTE_RE.match(title) or text.endswith(_GOES_ON):
        return True
    if _CUT_WORD_RE.search(text):
        return True
    if is_upper(title):
        return False
    limit = _MAX_NUMBERED_WORDS if number else _MAX_TITLE_WORDS
    is_long = len(text) > _MAX_LENGTH or (bool(number) and len(title.split()) > _MAX_WORDS)
    return is_long or (bool(_ENDS_SENTENCE_RE.search(text)) and len(title.split()) > limit)


def _is_numbered_title(block: str) -> bool:
    if "\n" in block or len(block) > _MAX_LENGTH or _HEADING_RE.match(block):
        return False
    text = plain_text(block)
    number = _NUMBER_RE.match(text)
    if not number or text.endswith(_GOES_ON) or _ENDS_SENTENCE_RE.search(text):
        return False
    title = text[number.end() :]
    is_bold = bool(_BOLD_RE.fullmatch(block.strip())) and len(title.split()) <= _MAX_WORDS
    return title[:1].isupper() and (is_upper(title) or is_bold)
