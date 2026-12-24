"""Rules that matter for forms, laws, exams, and reports rather than papers."""

from __future__ import annotations

from pathlib import Path

import pytest

from anypdf2md.domain.models import Document, Metadata, Section
from anypdf2md.metadata.title import resolve_general_title
from anypdf2md.postprocess.media import FigureAndTablePostProcessor
from anypdf2md.postprocess.structure import AcademicStructurePostProcessor
from anypdf2md.services.title_heading import without_title_heading


def _document(markdown: str) -> Document:
    return Document(source_pdf=Path("file.pdf"), backend_name="mineru", markdown=markdown)


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("Hydrology and Drainage", "Hydrology and Drainage"),
        ("5 de janeiro de 2024", "file"),
        ("January 5, 2024", "file"),
        ("Part I Taxpayer Number", "file"),
        ("READ THE INSTRUCTIONS BELOW:", "file"),
    ],
)
def test_general_title_rejects_dates_and_labels(heading: str, expected: str) -> None:
    document = _document(f"# {heading}\n\nText")
    document.metadata = Metadata(title=heading)
    document.sections = [Section(title=heading, level=1, page_number=1)]
    assert resolve_general_title(document) == expected


def test_general_title_ignores_headings_far_from_the_top() -> None:
    document = _document("Text. " * 200 + "\n\n## General Instructions\n\nMore")
    document.sections = [Section(title="General Instructions", level=2, page_number=1)]
    assert resolve_general_title(document) == "file"


def test_title_is_not_printed_twice() -> None:
    assert without_title_heading("# My Title\n\nText", "My title") == "Text"
    assert without_title_heading("Note\n\n# My Title", "My title") == "Note\n\n# My Title"


def test_legal_ordinals_become_text() -> None:
    processed = AcademicStructurePostProcessor().process(
        _document(r"§ $2^{\circ}O$ serviço" + "\n\n" + r"Art. $5^{\circ}$ São direitos")
    )
    assert "§ 2º O serviço" in processed.markdown
    assert "Art. 5º São direitos" in processed.markdown


def test_list_numbers_survive_a_gap() -> None:
    processed = AcademicStructurePostProcessor().process(_document("1. a\n2. b\n5. c\n6. d"))
    assert "1. a\n2. b\n" in processed.markdown
    assert "5\\. c" in processed.markdown


def test_each_caption_is_used_once() -> None:
    processed = FigureAndTablePostProcessor().process(
        _document(
            "![](figures/a.png)\n\nFigure 1. First plot\n\n"
            "![](figures/b.png)\n\nFigure 2. Second plot"
        )
    )
    assert "![Figure 1. First plot](figures/a.png)" in processed.markdown
    assert "![Figure 2. Second plot](figures/b.png)" in processed.markdown
