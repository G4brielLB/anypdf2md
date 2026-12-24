"""Unit tests for Phase 3 academic post-processors."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.domain.models import Document, Figure, Page
from anypdf2md.postprocess import (
    AcademicNoisePostProcessor,
    AcademicStructurePostProcessor,
    FigureAndTablePostProcessor,
)


def test_noise_postprocessor_removes_watermarks_page_numbers_and_running_headers() -> None:
    raw = "\n\n".join(
        [
            "CvF",
            (
                "This CVPR paper is the Open Access version, provided by the "
                "Computer Vision Foundation."
            ),
            (
                "Except for this watermark, it is identical to the accepted version; "
                "available on IEEE Xplore."
            ),
            "Authorized licensed use limited to: University of Exeter. Restrictions apply.",
            "<!-- page: 1 -->",
            "Running Journal Header 2024",
            "# Deep Vision for Smart Farms",
            "17201",
            "<!-- page: 2 -->",
            "Running Journal Header 2025",
            "Real paragraph content stays intact.",
            "17202",
            "<!-- page: 3 -->",
            "## Running Journal Header 2024",
            "1935",
            "Last paragraph.",
        ]
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=raw,
        pages=[Page(page_number=i, markdown=raw) for i in range(1, 7)],
    )

    processed = AcademicNoisePostProcessor().process(doc)
    assert "Open Access version" not in processed.markdown
    assert "Authorized licensed use" not in processed.markdown
    assert "Running Journal Header 2024" not in processed.markdown
    assert "17201" not in processed.markdown
    assert "1935" in processed.markdown  # A number that does not follow the pages is content
    assert "# Deep Vision for Smart Farms" in processed.markdown
    assert "Real paragraph content stays intact." in processed.markdown


def test_structure_postprocessor_normalizes_headings_and_latex_delimiters() -> None:
    raw = (
        "# Paper Title\n\n"
        "**Abstract**\n\n"
        "Summary with inline \\(x_i + y_i\\) math.\n\n"
        "## 1. Introduction\n\n"
        "Intro text.\n\n"
        "## 3. Proposed Dataset\n\n"
        "## 3.1. Image Collection\n\n"
        "## 3.1.1. Filtering Steps\n\n"
        "\\[E = mc^2\\]\n\n"
        "References\n\n"
        "[1] Doe, 2024.\n"
    )
    doc = Document(source_pdf=Path("paper.pdf"), backend_name="mineru", markdown=raw)
    processed = AcademicStructurePostProcessor().process(doc)

    assert "## Abstract" in processed.markdown
    assert "## 1. Introduction" in processed.markdown
    assert "### 3.1. Image Collection" in processed.markdown
    assert "#### 3.1.1. Filtering Steps" in processed.markdown
    assert "## References" in processed.markdown
    assert "$x_i + y_i$" in processed.markdown
    assert "$$\nE = mc^2\n$$" in processed.markdown
    levels = {s.title: s.level for s in processed.sections}
    assert levels["3.1. Image Collection"] == 3
    assert levels["3.1.1. Filtering Steps"] == 4


def test_figure_postprocessor_attaches_adjacent_caption_to_image_and_model() -> None:
    fig = Figure(figure_id="fig_001", page_number=2, filename="fig_001.jpg")
    raw = (
        "Intro text.\n\n"
        "![](figures/fig_001.jpg)\n\n"
        "Figure 1. Overview of the proposed multimodal architecture.\n\n"
        "Next paragraph."
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=raw,
        figures=[fig],
    )

    processed = FigureAndTablePostProcessor().process(doc)
    assert (
        "![Figure 1. Overview of the proposed multimodal architecture.](figures/fig_001.jpg)"
        in (processed.markdown)
    )
    assert processed.figures[0].caption == (
        "Figure 1. Overview of the proposed multimodal architecture."
    )
