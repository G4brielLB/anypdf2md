"""MinerU can write a line with its letters out of order, but the PDF has them right."""

from __future__ import annotations

import pytest

from anypdf2md.backends.garbled_lines import restore_garbled_lines
from anypdf2md.backends.mineru_layout import Block
from anypdf2md.backends.text_layer import Line

LINE = "Signed electronically by: JANE ROE - 15:17"
GARBLED = "i d l t i ll b JANE ROE  15 17 S gne e ec ron ca y y: - :"


def _restore(written: str, lines: list[str], kind: str = "text") -> tuple[str, str]:
    block = Block(1, kind, (0.1, 0.1, 0.9, 0.9), (written,))
    printed = [Line(x, (0.1, 0.2 + i * 0.05, 0.8, 0.22 + i * 0.05)) for i, x in enumerate(lines)]
    markdown = "Before" if block.is_running else f"Before\n\n{written}\n\nAfter"
    return restore_garbled_lines(markdown, [block], {1: printed}), block.texts[0]


def test_garbled_line_is_replaced_by_the_one_in_the_pdf() -> None:
    assert _restore(GARBLED, [LINE]) == (f"Before\n\n{LINE}\n\nAfter", LINE)
    assert _restore(GARBLED[1:], [LINE])[1] == LINE  # One letter is also lost
    assert _restore(GARBLED, [LINE], "footer") == ("Before", LINE)


def test_only_the_garbled_line_of_a_paragraph_changes() -> None:
    lines = ["The first line is right.", LINE, "(The last one too.)"]
    written = f"The first line is right. {GARBLED} (The last one too.)"
    assert _restore(written, lines)[1] == " ".join(lines)


@pytest.mark.parametrize(
    ("written", "line"),
    [
        (
            "the bias in Wq for each channel c as follows:c",
            "the bias in W cq for each channel c as follows:",
        ),
        ("CLAUSE FIRST - OBJECT", "C L AU S E FI R ST - O BJ E C T"),
        ("e) Prove that it keeps the terms", "e) P roro ve that it keeps the te terms"),
        ("$a _ { i } b c d e f g h i j k l m$", "a b c d e f g h i j k l m i"),
        ("i d l t i ll b JOHN DOE  15 17 S gne e ec ron ca y y: - :", LINE),
    ],
)
def test_other_differences_are_left_alone(written: str, line: str) -> None:
    assert _restore(written, [line])[1] == written


def test_a_line_written_twice_keeps_only_the_right_copy() -> None:
    line = "Stability: Waxing and waning"
    assert _restore(f"Stabilit Waxin and wanin {line}", [line])[1] == line


def test_lines_next_to_the_block_do_not_hide_the_right_copy() -> None:
    line = "Stability: Waxing and waning"
    written = f"Stabilit Waxin and wanin {line}"
    block = Block(1, "text", (0.37, 0.751, 0.533, 0.761), (written,))
    printed = [
        Line("Stage: Subacute", (0.372, 0.743, 0.47, 0.751)),
        Line(line, (0.372, 0.753, 0.53, 0.761)),
    ]
    assert restore_garbled_lines(written, [block], {1: printed}) == line


def test_a_line_that_is_printed_twice_stays() -> None:
    line = "Paid in full on this date"
    assert _restore(f"{line} {line}", [line, line])[1] == f"{line} {line}"
    assert _restore(f"{line} {line}", [line])[1] == f"{line} {line}"
