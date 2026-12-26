"""A header is only a copy of another when nothing but the number of the page changes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from test_running_lines import _last, _pdf

from anypdf2md.backends.text_layer import Line
from anypdf2md.domain.models import Document
from anypdf2md.postprocess import AcademicNoisePostProcessor
from anypdf2md.running_copies import is_copy, is_only_counter


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Document 148382349 - Page 3", "Document 148382349 - Page 4"),
        ("Autos 0001 fls. 1203", "Autos 0001 fls. 1204"),
        ("Página 3 de 9 - Contrato", "Página 4 de 9 - Contrato"),
    ],
)
def test_page_number_may_grow(old: str, new: str) -> None:
    assert is_copy(old, new, 1)
    assert not is_copy(old, new, 2)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Documento 88121 assinado em 12/05/2024", "Documento 88122 assinado em 13/05/2024"),
        ("Signed by Jane Roe on 3/9/2024", "Signed by Jane Roe on 4/9/2024"),
        ("Signed by Jane Roe on 3/9", "Signed by Jane Roe on 4/9/2024"),
        ("Assinado por Jane Roe em 3 de maio", "Assinado por Jane Roe em 4 de maio"),
        ("Signed by Jane Roe on May 3", "Signed by Jane Roe on May 4"),
        ("Valor total do recibo: R$ 3.500,00", "Valor total do recibo: R$ 4.500,00"),
        ("Valor total do recibo: R$ 3", "Valor total do recibo: R$ 4"),
        ("Recibo de pagamento mensal nº 3", "Recibo de pagamento mensal nº 4"),
        ("Anexo 3", "Anexo 4"),
        ("RECIBO DE ALUGUEL - PARCELA 3/6", "RECIBO DE ALUGUEL - PARCELA 4/6"),
        ("Depoimento da testemunha 3", "Depoimento da testemunha 4"),
        ("0001233-55.2024.8.26.0100", "0001234-55.2024.8.26.0100"),
    ],
)
def test_other_numbers_are_content(old: str, new: str) -> None:
    assert not is_copy(old, new, 1)


def test_only_a_page_counter_has_nothing_to_keep() -> None:
    assert is_only_counter("Página 3 de 10", 10)
    assert is_only_counter("- 3 -", 10)
    assert not is_only_counter("Anexo 3", 10)
    assert not is_only_counter("fls. 1203", 10)


def test_changed_signatures_and_bare_lawsuit_numbers_are_kept() -> None:
    signed = [[f"Documento 8812{n} assinado em 1{n}/05/2024"] for n in (1, 2, 3)]
    assert _last(signed) == {n: signed[n - 1] for n in (1, 2, 3)}
    assert _last([["0001234-55.2024.8.26.0100"]] * 3) == {3: ["0001234-55.2024.8.26.0100"]}
    autos = [["Autos 0003711"], ["Autos 0003711"], ["Autos 0007422"]]
    assert _last(autos) == {2: ["Autos 0003711"], 3: ["Autos 0007422"]}


def test_line_that_signs_is_kept_even_when_it_is_printed_once() -> None:
    assert _last([["Signed by JANE ROE"], ["Another short footer"]]) == {1: ["Signed by JANE ROE"]}


def _clean(pdf: Path, pages: list[str], *, keep: bool = True) -> str:
    markdown = "\n\n".join(f"<!-- page: {n} -->\n\n{text}" for n, text in enumerate(pages, 1))
    document = Document(source_pdf=pdf, backend_name="fake", markdown=markdown)
    return AcademicNoisePostProcessor(keep_last_copy=keep).process(document).markdown


@pytest.mark.parametrize("keep", [True, False])
def test_receipts_keep_their_amounts_and_dates(tmp_path: Path, keep: bool) -> None:
    lines = [f"Received R$ {n}.500,00 on 0{n}/05/2024" for n in range(1, 6)]
    pdf = _pdf(tmp_path / "a.pdf", lines)
    result = _clean(pdf, lines, keep=keep)
    assert all(line in result for line in lines)


def test_repeated_line_is_dropped_only_at_the_edge_and_its_last_copy_stays(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["Court of Justice of the State"] * 4)
    pages = [f"Body of the page {n}\n\nCourt of Justice of the State" for n in range(1, 5)]
    result = _clean(pdf, pages)
    assert result.count("Court of Justice of the State") == 1
    assert result.endswith("Court of Justice of the State")
    clause = "The tenant pays all the fees"
    assert _clean(pdf, [f"{page}\n\n{clause}" for page in pages]).count(clause) == 4


def test_header_below_a_tall_logo_is_dropped_but_a_clause_in_the_middle_is_not() -> None:
    def layers(top: float) -> SimpleNamespace:
        line = Line("Public Prosecution Office", (0.4, top, 0.6, top + 0.01))
        return SimpleNamespace(lines={n: [line] for n in range(1, 5)})

    pages = [f"Public Prosecution Office\n\nBody of the page {n}" for n in range(1, 5)]
    for top, copies in ((0.22, 1), (0.5, 4)):
        with patch("anypdf2md.postprocess.noise.TextLayers", return_value=layers(top)):
            assert _clean(Path("a.pdf"), pages).count("Public Prosecution Office") == copies


def test_equal_receipts_keep_their_amounts_and_removed_lines_are_reported(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", ["Court of Justice of the State"] * 4)
    page = "Court of Justice of the State\n\nAmount: R$ 1.500,00"
    markdown = "\n\n".join(f"<!-- page: {n} -->\n\n{page}" for n in range(1, 5))
    document = Document(source_pdf=pdf, backend_name="fake", markdown=markdown)
    result = AcademicNoisePostProcessor(keep_last_copy=True).process(document)
    assert result.markdown.count("R$ 1.500,00") == 4
    assert "Court of Justice" in result.warnings[0]


def test_each_joined_document_loses_its_repeated_footers(tmp_path: Path) -> None:
    footers = [f"Num. 14837{d} - Pag. {n}" for d in range(6) for n in range(1, 7)]
    pages = [f"Body of the page {i}\n\n{footer}" for i, footer in enumerate(footers)]
    result = _clean(_pdf(tmp_path / "a.pdf", footers), pages)
    assert [result.count(f"Num. 14837{d}") for d in range(6)] == [1] * 6


def test_paper_keeps_the_last_copy_of_a_signature(tmp_path: Path) -> None:
    pages = [f"Body of the page {n}\n\nSigned by JANE ROE" for n in range(1, 5)]
    assert _clean(tmp_path / "a.pdf", pages, keep=False).count("Signed by JANE ROE") == 1


def test_huge_number_is_not_a_page() -> None:
    assert not is_copy("Page " + "1" * 5000, "Page " + "2" * 5000, 1)
    assert not is_only_counter("1" * 5000, 10)
