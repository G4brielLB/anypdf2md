"""Content that MinerU leaves out must come back from the PDF, or at least as a picture."""

from __future__ import annotations

from pathlib import Path

import pytest

from anypdf2md.backends.mineru_layout import Block, locate_blocks
from anypdf2md.backends.recovery import MissingContentRecovery
from anypdf2md.backends.text_layer import TextLayers

_WIDTH, _HEIGHT = 600, 800
Text = tuple[float, float, str]


def _pdf(path: Path, pages: list[list[Text]]) -> Path:
    """Write a PDF with text at (x, y from the top), in 12 pt Helvetica."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", ""]
    objects.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = []
    for texts in pages:
        stream = "".join(
            f"BT /F1 12 Tf {x} {_HEIGHT - y} Td ({text}) Tj ET\n" for x, y, text in texts
        )
        kids.append(f"{len(objects) + 1} 0 R")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_WIDTH} {_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects) + 2} 0 R >>"
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}endstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    body, offsets = "%PDF-1.4\n", []
    for number, item in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{item}\nendobj\n"
    xref = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    path.write_text(
        f"{body}xref\n0 {size}\n0000000000 65535 f \n{xref}"
        f"trailer << /Size {size} /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n",
        encoding="latin-1",
    )
    return path


def _block(page: int, kind: str, top: float, bottom: float, text: str = "") -> Block:
    left, right = 40 / _WIDTH, 560 / _WIDTH
    box = (left, top / _HEIGHT, right, bottom / _HEIGHT)
    return Block(page=page, kind=kind, bbox=box, texts=(text,) if text else ())


def _run(
    tmp_path: Path,
    markdown: str,
    blocks: list[Block],
    pages: list[list[Text]],
    *,
    running_text: bool = False,
) -> tuple[str, list[str]]:
    locate_blocks(markdown, blocks)
    recovery = MissingContentRecovery(markdown, blocks, tmp_path)
    result = recovery.run(
        _pdf(tmp_path / "x.pdf", pages),
        range(1, len(pages) + 1),
        trust_text_layer=True,
        running_text=running_text,
    )
    return result, recovery.warnings


_QUESTION = "What is the share of students below the average weight?"
_NEXT = "The next question starts here with its own statement."


def test_text_outside_every_block_returns_below_the_text_above_it(tmp_path: Path) -> None:
    blocks = [_block(1, "text", 285, 305, _QUESTION), _block(1, "text", 485, 505, _NEXT)]
    page: list[Text] = [
        (50, 300, _QUESTION),
        (50, 330, "A"),
        (75, 330, "10"),
        (50, 350, "B"),
        (75, 350, "20"),
        (50, 500, _NEXT),
    ]

    result, warnings = _run(tmp_path, f"{_QUESTION}\n\n{_NEXT}", blocks, [page])

    assert result.split("\n\n") == ["<!-- page: 1 -->", _QUESTION, "A 10", "B 20", _NEXT]
    assert len(warnings) == 1
    assert "Page 1" in warnings[0]


def test_nothing_changes_when_every_line_is_in_a_block(tmp_path: Path) -> None:
    blocks = [_block(1, "text", 285, 305, _QUESTION)]
    result, warnings = _run(tmp_path, _QUESTION, blocks, [[(50, 300, _QUESTION)]])
    assert result == f"<!-- page: 1 -->\n\n{_QUESTION}"
    assert warnings == []


def test_stacked_text_becomes_a_picture(tmp_path: Path) -> None:
    blocks = [_block(1, "text", 285, 305, _QUESTION)]
    fraction: list[Text] = [(50, 340, "1234"), (50, 347, "5678")]
    result, _ = _run(tmp_path, _QUESTION, blocks, [[(50, 300, _QUESTION), *fraction]])
    assert "![Picture from page 1](images/recovered_p1_" in result
    assert "1234" not in result
    assert len(list((tmp_path / "images").glob("*.png"))) == 1


def test_repeated_page_headers_are_not_recovered(tmp_path: Path) -> None:
    texts = [f"Paragraph {word} with enough letters to be found." for word in ("one", "two", "six")]
    blocks = [_block(i, "text", 285, 305, text) for i, text in enumerate(texts, start=1)]
    pages: list[list[Text]] = [
        [(50, 30, f"Annual report {i}"), (50, 300, text)] for i, text in enumerate(texts, start=1)
    ]
    result, warnings = _run(tmp_path, "\n\n".join(texts), blocks, pages)
    assert "Annual report" not in result
    assert warnings == []


@pytest.mark.parametrize("running_text", [True, False])
def test_unique_headers_return_only_when_asked(tmp_path: Path, running_text: bool) -> None:
    blocks = [
        _block(1, "header", 20, 40, "Request for Taxpayer Number"),
        _block(1, "text", 285, 305, _QUESTION),
    ]
    page: list[Text] = [(50, 35, "Request for Taxpayer Number"), (50, 300, _QUESTION)]
    result, _ = _run(tmp_path, _QUESTION, blocks, [page], running_text=running_text)
    assert ("Request for Taxpayer Number" in result) is running_text


def test_blank_page_is_silent(tmp_path: Path) -> None:
    blocks = [_block(1, "text", 285, 305, _QUESTION)]
    result, warnings = _run(tmp_path, _QUESTION, blocks, [[(50, 300, _QUESTION)], []])
    assert "page: 2" not in result
    assert warnings == []


def test_large_scanned_table_keeps_its_picture(tmp_path: Path) -> None:
    table = "<table><tr><td>1</td></tr></table>"
    blocks = [_block(1, "table", 100, 700, table)]
    blocks[0].image = "images/t.webp"
    result, _ = _run(tmp_path, table, blocks, [[]])
    assert result.endswith(f"{table}\n\n![Scanned table](images/t.webp)")


def test_text_missing_from_a_table_returns_with_its_picture(tmp_path: Path) -> None:
    table = "<table><tr><td>Requisition number</td></tr></table>"
    blocks = [_block(1, "table", 100, 700, table)]
    blocks[0].image = "images/t.webp"
    page: list[Text] = [(50, 120, "Order for commercial products"), (50, 200, "Requisition number")]
    result, warnings = _run(tmp_path, table, blocks, [page])
    assert result.endswith("Order for commercial products\n\n![Table from page 1](images/t.webp)")
    assert len(warnings) == 1


def test_repeated_title_is_found_on_its_own_page() -> None:
    markdown = "Contents list\n\nSafety\n\nIntro text\n\n## Safety\n\nWear a helmet"
    blocks = [
        _block(1, "text", 0, 1, "Contents list"),
        _block(1, "text", 1, 2, "Safety"),
        _block(2, "text", 0, 1, "Intro text"),
        _block(3, "paragraph_title", 0, 1, "Safety"),
        _block(3, "text", 1, 2, "Wear a helmet"),
    ]
    locate_blocks(markdown, blocks)
    assert blocks[1].start == markdown.index("Safety")
    assert blocks[3].start == markdown.index("## Safety")


def test_overlapping_copies_of_the_text_return_once(tmp_path: Path) -> None:
    lost = "This paragraph was printed twice in the same place."
    page: list[Text] = [(50, 300, _QUESTION), (50, 400, lost), (50.3, 400, lost)]

    result, _ = _run(tmp_path, _QUESTION, [_block(1, "text", 285, 305, _QUESTION)], [page])

    assert result.split("\n\n") == ["<!-- page: 1 -->", _QUESTION, lost]


def test_first_line_returns_even_when_the_next_page_has_a_similar_one(tmp_path: Path) -> None:
    similar = "1. The appealed ruling examined and decided the whole matter."
    blocks = [_block(1, "text", 85, 105, _QUESTION), _block(2, "text", 85, 105, similar)]
    pages: list[list[Text]] = [
        [
            (50, 100, _QUESTION),
            (50, 300, "1. The appealed ruling examined, with reasons,"),
            (50, 316, "every constitutional question raised by the parties."),
        ],
        [(50, 100, similar)],
    ]

    result, _ = _run(tmp_path, f"{_QUESTION}\n\n{similar}", blocks, pages)

    assert (
        "1. The appealed ruling examined, with reasons, every constitutional question raised "
        "by the parties." in result
    )


def test_party_returns_when_its_name_and_its_role_are_in_other_lines(tmp_path: Path) -> None:
    first = "APPELLANT: WORKERS PARTY - WP"
    decision = "The appeals of the Workers Party and of the National Liberal Party - NLP fail."
    lost = "APPELLANT: NATIONAL LIBERAL PARTY - NLP"
    blocks = [_block(1, "text", 85, 105, first), _block(1, "text", 485, 505, decision)]
    page: list[Text] = [(50, 100, first), (50, 200, lost), (50, 500, decision)]

    result, warnings = _run(tmp_path, f"{first}\n\n{decision}", blocks, [page])

    assert result.split("\n\n") == ["<!-- page: 1 -->", first, lost, decision]
    assert "NATIONAL LIBERAL" in warnings[0]


def test_line_already_written_in_one_place_does_not_return_twice(tmp_path: Path) -> None:
    line = "APPELLANT: NATIONAL LIBERAL PARTY - NLP"
    markdown = f"{_QUESTION}\n\n**APPELLANT:** NATIONAL LIBERAL PARTY - NLP"
    blocks = [_block(1, "text", 485, 505, _QUESTION)]
    page: list[Text] = [(50, 200, line), (50, 500, _QUESTION)]

    result, warnings = _run(tmp_path, markdown, blocks, [page])

    assert result.count("LIBERAL") == 1
    assert not warnings


def test_page_size_inherited_from_the_document_is_used(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "x.pdf", [[(50, 300, _QUESTION)]])
    box = f" /MediaBox [0 0 {_WIDTH} {_HEIGHT}]"
    data = pdf.read_text("latin-1").replace(box, " " * len(box))
    data = data.replace("<< /Type /Pages", f"<<{box} /Type /Pages")
    pdf.write_text(data, "latin-1")
    layers = TextLayers(pdf)
    line = layers.lines[1][0]
    assert line.box[3] == pytest.approx(300 / _HEIGHT, abs=0.01)


@pytest.mark.parametrize("trust", [True, False])
def test_similar_titles_at_the_top_of_two_pages_are_not_copies(tmp_path: Path, trust: bool) -> None:
    titles = ["CLAUSE EIGHT - DUTIES OF THE CONTRACTOR", "CLAUSE NINE - DUTIES OF THE CONTRACTED"]
    texts = ["The first page has its own text.", "The second page has another one."]
    pages: list[list[Text]] = [[(50, 40, "Cover of it")]]
    pages += [[(50, 300, text)] for text in texts]
    pdf = _pdf(tmp_path / "x.pdf", pages)
    blocks = [Block(1, "text", (0.0, 0.0, 1.0, 0.2), ("Cover of it",))]
    for page, (title, text) in enumerate(zip(titles, texts, strict=True), 2):
        blocks.append(Block(page, "header", (0.1, 0.02, 0.9, 0.05), (title,)))
        blocks.append(Block(page, "text", (0.0, 0.3, 1.0, 1.0), (text,)))
    markdown = "\n\n".join(["Cover of it", *texts])
    locate_blocks(markdown, blocks)
    recovery = MissingContentRecovery(markdown, blocks, tmp_path)
    result = recovery.run(pdf, [1, 2, 3], trust_text_layer=trust, running_text=True)
    assert all((title in result) == trust for title in titles)


@pytest.mark.parametrize("is_written", [False, True])
def test_long_number_lost_inside_a_block_returns_once(tmp_path: Path, is_written: bool) -> None:
    lawsuit, lost, similar = "0020411-53.2011.4.01.3900", "201139009318323", "201139009312322"
    heading = f"{lawsuit} {lost}" if is_written else lawsuit
    markdown = f"{similar}\n\n{heading}\n\n{_NEXT}"
    blocks = [
        _block(1, "text", 180, 205, similar),
        _block(1, "paragraph_title", 280, 325, heading),
        _block(1, "text", 480, 505, _NEXT),
    ]
    page: list[Text] = [
        (50, 200, similar),
        (50, 300, lawsuit),
        (50, 320, lost),
        (50, 500, _NEXT),
    ]

    result, warnings = _run(tmp_path, markdown, blocks, [page])

    assert result.count(lost) == 1
    assert result.index(lawsuit) < result.index(lost) < result.index(_NEXT)
    assert bool(warnings) is not is_written


def test_number_misread_in_a_table_returns_below_it(tmp_path: Path) -> None:
    right, wrong = "19052715164650000000056576143", "1905271516465000000056576143"
    table = f"<table><tr><td>Document</td><td>{wrong}</td></tr></table>"
    blocks = [_block(1, "table", 100, 700, table)]
    blocks[0].image = "images/t.webp"
    result, warnings = _run(tmp_path, table, blocks, [[(50, 120, "Document"), (250, 120, right)]])
    assert right in result.split("</table>")[1]
    assert right in warnings[0]


_CASE = "Irritability: Maximal"


def test_a_lost_line_returns_when_only_another_line_has_its_words(tmp_path: Path) -> None:
    """Clinical cases and contracts repeat almost the same lines."""
    first = "Severity: Maximal irritability: maximal in case one"
    blocks = [_block(1, "text", 285, 305, first), _block(1, "text", 485, 505, _NEXT)]
    page: list[Text] = [(50, 300, first), (50, 400, _CASE), (50, 500, _NEXT)]

    result, warnings = _run(tmp_path, f"{first}\n\n{_NEXT}", blocks, [page])

    assert result.split("\n\n") == ["<!-- page: 1 -->", first, _CASE, _NEXT]
    assert "Page 1" in warnings[0]


def test_a_line_that_is_written_outside_its_block_is_not_added_again(tmp_path: Path) -> None:
    source = f"{_QUESTION}\n\n{_CASE}\n\n{_NEXT}"
    blocks = [_block(1, "text", 285, 305, _QUESTION), _block(1, "text", 485, 505, _NEXT)]
    page: list[Text] = [(50, 300, _QUESTION), (50, 400, _CASE), (50, 500, _NEXT)]

    result, warnings = _run(tmp_path, source, blocks, [page])

    assert result.count(_CASE) == 1
    assert warnings == []


def test_text_inside_a_figure_does_not_take_the_copy_of_another_line(tmp_path: Path) -> None:
    source = f"{_QUESTION}\n\n{_CASE}\n\n{_NEXT}"
    figure = _block(1, "image", 585, 705)
    blocks = [
        _block(1, "text", 285, 305, _QUESTION),
        _block(1, "text", 485, 505, _NEXT),
        figure,
    ]
    page: list[Text] = [
        (50, 300, _QUESTION),
        (50, 400, _CASE),
        (50, 500, _NEXT),
        (50, 650, _CASE),
    ]

    result, _ = _run(tmp_path, source, blocks, [page])

    assert result.count(_CASE) == 1


def test_a_line_that_only_the_margin_of_a_block_reaches_is_recovered(tmp_path: Path) -> None:
    """In small print, the block of a line is close enough to the next one to seem to have it."""
    above = "Severe: Maximal"
    blocks = [_block(1, "text", 288, 305, above), _block(1, "text", 314, 505, _NEXT)]
    page: list[Text] = [(50, 300, above), (50, 311, _CASE), (50, 500, _NEXT)]

    result, warnings = _run(tmp_path, f"{above}\n\n{_NEXT}", blocks, [page])

    assert result.split("\n\n") == ["<!-- page: 1 -->", above, _CASE, _NEXT]
    assert "Page 1" in warnings[0]


def test_a_formula_inside_a_block_is_not_taken_for_a_lost_line(tmp_path: Path) -> None:
    source = r"Here the value is $\\frac { a } { b }$ for every one of the cases"
    blocks = [_block(1, "text", 280, 325, source)]
    page: list[Text] = [(50, 300, "Here the value is a/b for"), (50, 320, "every one of the cases")]
    result, warnings = _run(tmp_path, source, blocks, [page])
    assert result == f"<!-- page: 1 -->\n\n{source}"
    assert warnings == []


@pytest.mark.parametrize("kind", ["text", "table"])
def test_a_misread_hash_is_added(tmp_path: Path, kind: str) -> None:
    right = "114c42c4c7528907a496dd57dacde782ba2ff3d91c97250da864ba06146b6fed"
    wrong = right.replace("a496", " 496")
    source = f"<table><tr><td>{wrong}</td></tr></table>" if kind == "table" else wrong
    blocks = [_block(1, kind, 280, 325, source)]
    blocks[0].image = "images/t.webp" if kind == "table" else ""
    result, warnings = _run(tmp_path, source, blocks, [[(50, 300, right)]])
    assert result.count(right) == 1
    assert "Page 1" in warnings[0]


def test_a_number_restored_as_a_header_is_not_added_again(tmp_path: Path) -> None:
    lawsuit = "0019611-25.2011.4.01.3900"
    blocks = [_block(1, "header", 288, 302, lawsuit), _block(1, "text", 299, 340, _QUESTION)]
    page: list[Text] = [(50, 300, lawsuit), (50, 330, _QUESTION)]
    result, _ = _run(tmp_path, _QUESTION, blocks, [page], running_text=True)
    assert result.count(lawsuit) == 1
