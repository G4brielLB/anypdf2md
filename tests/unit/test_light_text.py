"""The light tier cuts paragraphs and repeats logos; only sure cases are repaired."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from anypdf2md.backends.light_text import join_cut_paragraphs, without_running_images
from anypdf2md.backends.mineru_layout import Block, locate_blocks
from anypdf2md.backends.text_layer import Line

FULL = 0.9  # Right edge of a line that has no space for one more word


def _join(texts: list[tuple[str, float]], *, gap: float = 0.01) -> str:
    """Join paragraphs of one line each, given with the right edge of the line."""
    markdown = "\n\n".join(text for text, _ in texts)
    blocks, lines, top = [], [], 0.1
    for text, right in texts:
        box = (0.1, top, right, top + 0.02)
        blocks.append(Block(1, "text", box, (text.lstrip("# "),)))
        lines.append(Line(text.strip("#* "), box))
        top += 0.02 + gap
    blocks.append(Block(1, "text", (0.1, 0.9, FULL, 0.92), ("Last line",)))
    locate_blocks(markdown, blocks)
    return join_cut_paragraphs(markdown, blocks, {1: lines})


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("the duty to", "**defend it.**", "the duty to **defend it.**"),
        (
            "## 2. The appeal does not serve to",
            "review it.",
            "2. The appeal does not serve to review it.",
        ),
        ("## The court has", "## decided it.", "The court has decided it."),
    ],
)
def test_paragraph_cut_at_the_end_of_a_full_line_is_joined(
    first: str, second: str, expected: str
) -> None:
    assert _join([(first, FULL), (second, 0.5)]) == expected
    assert _join([(first, 0.4), (second, 0.5)]) == f"{first}\n\n{second}"
    assert _join([(first, FULL), (second, 0.5)], gap=0.1) == f"{first}\n\n{second}"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("It ends.", "next"),
        ("the penalties and", "b) the end"),
        ("i - pay the amount", "ii - return the vehicle"),
        ("## Title", "The text"),
        ("**CITY HALL**", "of the page before"),
    ],
)
def test_other_paragraphs_stay_apart_even_after_a_full_line(first: str, second: str) -> None:
    assert _join([(first, FULL), (second, 0.5)]) == f"{first}\n\n{second}"


def test_title_and_short_lines_are_not_joined_to_the_text_below() -> None:
    texts = [("## DECISION", 0.3), ("seen and reported", 0.4), ("alpha company", 0.35)]
    assert _join(texts) == "## DECISION\n\nseen and reported\n\nalpha company"


def _picture(path: Path, text: str) -> None:
    image = Image.new("RGB", (240, 96), "white")
    ImageDraw.Draw(image).text((20, 30), text, fill="black", font_size=30)
    image.save(path)


def _same_place(names: list[str]) -> tuple[str, list[Block]]:
    box = (0.4, 0.0, 0.6, 0.1)
    blocks = [Block(number, "image", box, (), image=name) for number, name in enumerate(names, 1)]
    return "\n\n".join(f"Page {name}\n\n![]({name})" for name in names), blocks


def test_repeated_logo_is_kept_once(tmp_path: Path) -> None:
    names = ["1.png", "2.png", "3.png"]
    for name in names:
        _picture(tmp_path / name, "LOGO")
    markdown, blocks = _same_place(names)
    result, kept = without_running_images(markdown, blocks, tmp_path)
    assert result == "Page 1.png\n\n![](1.png)\n\nPage 2.png\n\nPage 3.png"
    assert kept == blocks[:1]


def test_different_signatures_in_the_same_place_are_all_kept(tmp_path: Path) -> None:
    names = ["1.png", "2.png", "3.png", "4.png"]
    for name, signature in zip(names, ("J. Doe", "A. Roe", "M. Poe", "J. Doe"), strict=True):
        _picture(tmp_path / name, signature)
    markdown, blocks = _same_place(names)
    assert without_running_images(markdown, blocks, tmp_path) == (markdown, blocks)
