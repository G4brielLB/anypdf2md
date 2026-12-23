"""Unit tests for PageAlignmentPostProcessor."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.domain.models import Document, Figure, Page, Section, Table
from anypdf2md.postprocess import PageAlignmentPostProcessor


def test_page_alignment_splits_markdown_using_pdf_page_anchors() -> None:
    markdown = (
        "# Paper Title\n\n"
        "First page discusses precision livestock monitoring in barns.\n\n"
        "## 2. Methods\n\n"
        "Second page introduces the depth camera acquisition pipeline.\n\n"
        "![Figure 1](figures/fig_001.webp)\n\n"
        "## 3. Results\n\n"
        "Third page presents quantitative evaluation results across farms.\n\n"
        "| Model | Score |\n|---|---|\n| Ours | 0.95 |\n"
    )
    pdf_texts = [
        "Paper Title First page discusses precision livestock monitoring in barns.",
        "2. Methods Second page introduces the depth camera acquisition pipeline.",
        "3. Results Third page presents quantitative evaluation results across farms.",
    ]

    slices = PageAlignmentPostProcessor._split_markdown_by_pages(markdown, pdf_texts, 3)
    assert len(slices) == 3
    assert "First page discusses" in slices[0]
    assert "Second page introduces" in slices[1]
    assert "Third page presents" in slices[2]

    doc = Document(
        source_pdf=Path("nonexistent.pdf"),
        backend_name="mineru",
        markdown=markdown,
        pages=[Page(page_number=i, markdown=slices[i - 1]) for i in range(1, 4)],
        sections=[
            Section(title="2. Methods", level=2, page_number=1),
            Section(title="3. Results", level=2, page_number=1),
        ],
        figures=[Figure(figure_id="fig_001", page_number=1, filename="fig_001.webp")],
        tables=[
            Table(
                table_id="table_1",
                page_number=1,
                markdown="| Model | Score |\n|---|---|\n| Ours | 0.95 |",
            )
        ],
    )
    PageAlignmentPostProcessor._assign_element_page_numbers(doc)
    assert doc.sections[0].page_number == 2
    assert doc.sections[1].page_number == 3
    assert doc.figures[0].page_number == 2
    assert doc.tables[0].page_number == 3
