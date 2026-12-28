"""Repairs lines that MinerU wrote with the letters out of order.

It sometimes writes all the high letters of a line and then all the low ones: "Signed by" becomes
"S i ne b g d y". The same line of the PDF text layer has them in the right order. It can also write
a line twice, the first time without some letters.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher

from anypdf2md.backends.mineru_layout import Block
from anypdf2md.backends.text_layer import Line, covers, join_words

_MIN_LETTERS = 12
_MIN_SHARE = 0.9  # A few letters may also be lost
_MIN_EXTRA_WORDS = 1.5  # The damage breaks words into loose letters
_MARKUP = ("$", "<", "](", "![", "`", "|", "*")


def restore_garbled_lines(
    markdown: str, blocks: Sequence[Block], lines: Mapping[int, list[Line]]
) -> str:
    """Return the Markdown with these lines as the PDF has them, and update the blocks."""
    joined: dict[int, list[Line]] = {}
    for block in blocks:
        if not block.texts or any(mark in block.texts[0] for mark in _MARKUP):
            continue
        old = block.texts[0]
        if block.page not in joined:
            joined[block.page] = join_words(lines.get(block.page, []))
        inside = [x for x in joined[block.page] if covers(block.bbox, x.box)]
        inside.sort(key=lambda x: x.box[1])
        # In small print, the margin of a block also reaches the lines next to it
        top, bottom = block.bbox[1], block.bbox[3]
        own = [x.text for x in inside if top <= (x.box[1] + x.box[3]) / 2 <= bottom]
        new = _without_damaged_copy(old, " ".join(own))
        if new == old:
            new = _restore(old, [x.text for x in inside])
        if new == old or (not block.is_running and markdown.count(old) != 1):
            continue
        if not block.is_running:
            markdown = markdown.replace(old, new)
        block.texts = (new, *block.texts[1:])
    return markdown


def _without_damaged_copy(text: str, printed: str) -> str:
    """Return what the PDF prints when the block has it twice, the first time with lost letters.

    "Stability: Waxing" can come as "Stabilit Waxin Stability: Waxing", from a line cut too low.
    """
    ours, original = _letters(text).casefold(), _letters(printed).casefold()
    if len(original) < _MIN_LETTERS or not 1.6 <= len(ours) / len(original) <= 2.05:
        return text
    damaged, copy = ours[: -len(original)], ours[-len(original) :]
    is_copy = SequenceMatcher(None, copy, original, autojunk=False).ratio() >= _MIN_SHARE
    # A damaged copy only lost letters: a line that is printed twice has all of them
    is_damaged = damaged != original and _is_part(damaged, original)
    return printed if is_copy and is_damaged else text


def _restore(text: str, lines: Sequence[str]) -> str:
    """Replace what is between two lines found in the text, when it is the line between them."""
    positions = [index for index, char in enumerate(text) if char.isalnum()]
    letters = "".join(text[index] for index in positions)
    found: list[tuple[int, int] | None] = []
    cursor = 0
    for line in lines:
        wanted = _letters(line)
        start = letters.find(wanted, cursor) if wanted else -1
        found.append((start, start + len(wanted)) if start >= 0 else None)
        cursor = start + len(wanted) if start >= 0 else cursor
    for index in reversed(range(len(lines))):
        before = found[index - 1] if index else (0, 0)
        after = found[index + 1] if index + 1 < len(lines) else (len(letters), len(letters))
        if found[index] or not before or not after:
            continue
        start = _after_word(text, positions[before[1] - 1]) if before[1] else 0
        end = _before_word(text, positions[after[0]]) if after[0] < len(letters) else len(text)
        if start < end and _is_garbled_copy(text[start:end], lines[index]):
            text = " ".join(
                x for x in (text[:start].rstrip(), lines[index], text[end:].lstrip()) if x
            )
    return text


def _after_word(text: str, index: int) -> int:
    while index < len(text) and not text[index].isspace():
        index += 1
    return index


def _before_word(text: str, index: int) -> int:
    while index > 0 and not text[index - 1].isspace():
        index -= 1
    return index


def _is_garbled_copy(written: str, line: str) -> bool:
    ours, original = _letters(written), _letters(line)
    return (
        len(original) >= _MIN_LETTERS
        and len(ours) >= len(original) * _MIN_SHARE
        and not Counter(ours) - Counter(original)
        and not _is_part(ours, original)
        and len(written.split()) >= len(line.split()) * _MIN_EXTRA_WORDS
        and not _has_all_words(ours, line)
    )


def _has_all_words(letters: str, line: str) -> bool:
    """Tell whether only the words are in another order, where the PDF may be the wrong one."""
    return all(_letters(word) in letters for word in line.split())


def _is_part(letters: str, original: str) -> bool:
    """Tell whether the letters are in the same order, so none of them moved."""
    rest = iter(original)
    return all(letter in rest for letter in letters)


def _letters(text: str) -> str:
    return "".join(char for char in text if char.isalnum())
