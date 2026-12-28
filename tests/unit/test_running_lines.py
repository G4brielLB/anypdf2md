"""A footer that repeats is written once, because it may have a signature that is nowhere else."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import pypdf
import pytest
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from anypdf2md.backends.mineru_layout import Block, locate_blocks
from anypdf2md.backends.recovery import MissingContentRecovery
from anypdf2md.backends.running_lines import is_evidence, last_copies
from anypdf2md.backends.text_layer import Line, TextLayers

SIGNATURE = "Signed by JANE ROE - 25/03/2020 15:15"
FOOTER = (0.1, 0.93, 0.9, 0.99)


def _last(pages: list[list[str]], box: tuple[float, float, float, float] = FOOTER) -> object:
    lines = {
        number: [
            Line(text, (box[0], box[1] + i * 0.02, box[2], box[1] + i * 0.02 + 0.01))
            for i, text in enumerate(texts)
        ]
        for number, texts in enumerate(pages, 1)
    }
    found = last_copies(cast(TextLayers, SimpleNamespace(lines=lines)))
    return {page: [line.text for line in kept] for page, kept in found.items()}


def test_last_copy_is_kept_when_only_the_page_number_changes() -> None:
    pages = [[SIGNATURE, f"Document 148382349 - Page {n}"] for n in (1, 2, 3)]
    assert _last(pages) == {3: pages[2]}


def test_each_document_inside_the_file_keeps_its_signature() -> None:
    other = "Signed by JANE ROE - 02/04/2021 09:30"
    assert _last([[SIGNATURE], [SIGNATURE], [other], [other]]) == {2: [SIGNATURE], 4: [other]}


def test_page_counters_and_lines_in_the_middle_are_not_kept() -> None:
    assert _last([[f"Page {n} of 3"] for n in (1, 2, 3)]) == {}
    assert _last([[SIGNATURE]] * 3, (0.1, 0.5, 0.9, 0.52)) == {}


def test_text_along_the_margin_is_kept() -> None:
    lines = {n: [Line(SIGNATURE, (0.96, 0.2, 0.98, 0.7))] for n in (1, 2)}
    layers = cast(TextLayers, SimpleNamespace(lines=lines))
    assert list(last_copies(layers)) == [2]


def _pdf(path: Path, footers: list[str]) -> Path:
    writer = pypdf.PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for number, footer in enumerate(footers, 1):
        stream = DecodedStreamObject()
        text = f"BT /F1 12 Tf 40 300 Td (Body of the page {number}) Tj ET\n"
        stream.set_data(f"{text}BT /F1 8 Tf 40 10 Td ({footer}) Tj ET".encode())
        page = writer.add_blank_page(400, 400)
        fonts = DictionaryObject({NameObject("/F1"): font})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    return path


@pytest.mark.parametrize("trust", [True, False])
def test_repeated_signature_is_written_once_on_the_last_page(tmp_path: Path, trust: bool) -> None:
    pdf = _pdf(tmp_path / "a.pdf", [SIGNATURE] * 3)
    markdown = "\n\n".join(f"Body of the page {number}" for number in (1, 2, 3))
    blocks = []
    for number in (1, 2, 3):
        body = Block(number, "text", (0.1, 0.2, 0.9, 0.3), (f"Body of the page {number}",))
        blocks += [body, Block(number, "footer", (0.05, 0.94, 0.9, 0.99), (SIGNATURE,))]
    locate_blocks(markdown, blocks)
    recovery = MissingContentRecovery(markdown, blocks, tmp_path)
    result = recovery.run(pdf, [1, 2, 3], trust_text_layer=trust, running_text=True)
    assert result.endswith(f"Body of the page 3\n\n{SIGNATURE}")
    assert result.count(SIGNATURE) == 1
    assert recovery.warnings == []


@pytest.mark.parametrize("trust", [True, False])
@pytest.mark.parametrize("footer", [SIGNATURE, "Journal of Tests, March 2020"])
def test_paper_without_its_signature_has_one_warning(
    tmp_path: Path, trust: bool, footer: str
) -> None:
    pdf = _pdf(tmp_path / "a.pdf", [footer] * 3)
    markdown = "\n\n".join(f"Body of the page {number}" for number in (1, 2, 3))
    blocks = []
    for number in (1, 2, 3):
        body = Block(number, "text", (0.1, 0.2, 0.9, 0.3), (f"Body of the page {number}",))
        other = Block(number, "footer", (0.05, 0.9, 0.9, 0.93), ("Other footer",))
        blocks += [body, Block(number, "footer", (0.05, 0.94, 0.9, 0.99), (footer,)), other]
    locate_blocks(markdown, blocks)
    recovery = MissingContentRecovery(markdown, blocks, tmp_path)
    result = recovery.run(pdf, [1, 2, 3], trust_text_layer=trust, running_text=False)
    assert footer not in result
    assert len(recovery.warnings) == (1 if footer == SIGNATURE else 0)
    assert all(footer in warning for warning in recovery.warnings)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (SIGNATURE, True),
        ("Número do documento: 20032515151703600000145947977", True),
        ("code A079-2EBC-2576-57FC", True),
        ("John Doe - 25/03/2020 15:15:17", True),
        ("Downloaded on June 08,2020 at 03:45:00 UTC from IEEE Xplore.", False),
        ("https://doi.org/10.1590/S1413-247820192400361234", False),
        ("Journal of Tests 2021; 37(1): 12-34", False),
        ("Smith et al., received 25/03/2020", False),
    ],
)
def test_evidence_is_not_the_usual_footer_of_a_paper(text: str, expected: bool) -> None:
    assert is_evidence(text) is expected


def test_repeated_footer_that_cannot_be_read_is_reported(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["S i g n e d b y J a n e R o e"] * 2)
    markdown = "Body of the page 1\n\nBody of the page 2"
    blocks = [
        Block(number, "text", (0.1, 0.2, 0.9, 0.3), (f"Body of the page {number}",))
        for number in (1, 2)
    ]
    locate_blocks(markdown, blocks)
    recovery = MissingContentRecovery(markdown, blocks, tmp_path)
    recovery.run(pdf, [1, 2], trust_text_layer=True, running_text=True)
    assert any("could not be read" in warning for warning in recovery.warnings)


def test_page_with_only_a_recovered_footer_gets_its_own_marker(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", [SIGNATURE] * 3)
    block = Block(1, "text", (0.1, 0.2, 0.9, 0.3), ("Body of the page 1",))
    locate_blocks("Body of the page 1", [block])
    recovery = MissingContentRecovery("Body of the page 1", [block], tmp_path)
    result = recovery.run(pdf, [1, 2, 3], trust_text_layer=True, running_text=True)
    assert result.count("<!-- page: 3 -->") == 1
    assert result.index("<!-- page: 3 -->") < result.index(SIGNATURE)


def test_scan_keeps_a_changed_signature() -> None:
    texts = ["Signed by JANE ROE 12/05/2024", "Signed by JANE ROE 13/05/2024", "Page 3"]
    blocks = [Block(n, "footer", FOOTER, (text,)) for n, text in enumerate(texts, 1)]
    recovery = MissingContentRecovery("", blocks, Path())
    recovery._restore_running_text(set(), 3, is_scan=True)
    assert [item.text for item in recovery._insertions][:2] == texts[:2]


def test_missing_value_of_a_form_field_is_reported(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["footer"])
    recovery = MissingContentRecovery("Name: Jane Roe", [], tmp_path)
    with patch(
        "anypdf2md.backends.recovery.filled_fields", return_value={1: ["Jane Roe", "Lot 42"]}
    ):
        recovery.run(pdf, [1], trust_text_layer=False, running_text=True)
    report = next(x for x in recovery.warnings if "form field" in x)
    assert "Lot 42" in report and "Jane Roe" not in report


def test_scan_keeps_each_signer_and_the_last_copy_of_each() -> None:
    text = "Documento assinado eletronicamente por {}, Juiz de Direito, em 02/02/2024"
    names = ["ANA SILVA LIMA", "ANA SILVA LIMA", "ANA SILVA LEMOS", ""]
    blocks = [Block(n, "footer", FOOTER, (text.format(x),)) for n, x in enumerate(names, 1) if x]
    recovery = MissingContentRecovery("", blocks, Path())
    recovery._restore_running_text(set(), 4, is_scan=True)
    assert [(x.page, "LEMOS" in x.text) for x in recovery._insertions] == [(2, False), (3, True)]


def test_scan_keeps_receipts_with_other_amounts() -> None:
    texts = [f"Recibo 881{n} no valor de R$ {n}.500,00" for n in range(1, 4)]
    blocks = [Block(n, "footer", FOOTER, (text,)) for n, text in enumerate(texts, 1)]
    recovery = MissingContentRecovery("", blocks, Path())
    recovery._restore_running_text(set(), 3, is_scan=True)
    assert [item.text for item in recovery._insertions] == texts


def test_damaged_copies_of_a_signature_are_not_kept_when_the_pdf_has_text() -> None:
    texts = [
        f"Assinado eletronicamente por: JANE ROE - 25/03/2020 15:15:17 Pág. {n}" for n in (1, 2)
    ]
    blocks = [Block(1, "footer", FOOTER, (texts[0][2:],)), Block(2, "footer", FOOTER, (texts[1],))]
    recovery = MissingContentRecovery("", blocks, Path())
    recovery._restore_running_text(set(), 2, is_scan=False)
    assert [item.page for item in recovery._insertions] == [2]
