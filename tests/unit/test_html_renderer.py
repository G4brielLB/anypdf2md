"""Unit tests for standalone semantic HTML export renderer and CLI --html flag."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from anypdf2md.cli.app import app
from anypdf2md.domain.models import Document, Metadata, Page
from anypdf2md.services.html_renderer import JinjaHtmlRenderer

runner = CliRunner()


def test_html_renderer_preserves_merged_tables_and_protects_latex_math() -> None:
    markdown = (
        "## 1. Method\n\n"
        "Inline formula $x_i + y_j * z_k$ stays raw.\n\n"
        "$$\n\\sum_{i=1}^{n} w_i x_i\n$$\n\n"
        '<table><tr><th colspan="2">Group</th></tr><tr><td>1</td><td>2</td></tr></table>\n\n'
        "![Figure 1. Architecture](figures/fig_001.png)\n"
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=markdown,
        metadata=Metadata(
            title="Test HTML Paper",
            authors=["Silva, Maria"],
            year=2025,
            doi="10.1000/html",
            abstract="Clean abstract.",
        ),
    )

    html_output = JinjaHtmlRenderer().render(doc, "silva2025test")
    assert "<!DOCTYPE html>" in html_output
    assert 'data-citekey="silva2025test"' in html_output
    assert '<th colspan="2">Group</th>' in html_output
    assert '<span class="math-inline">$x_i + y_j * z_k$</span>' in html_output
    assert '<div class="math-display">$$\\sum_{i=1}^{n} w_i x_i$$</div>' in html_output
    assert 'src="figures/fig_001.png"' in html_output
    assert "<em>" not in html_output


def test_cli_convert_with_html_flag_writes_html_file(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    fake_doc = Document(
        source_pdf=sample_minimal_pdf,
        backend_name="docling",
        markdown="# Edge Vision\n\n## 1. Intro\n\nBody with $a_1 + b_2$.",
        pages=[Page(page_number=1, markdown="Body with $a_1 + b_2$.")],
        metadata=Metadata(
            title="Edge Vision for Precision Livestock",
            authors=["Alice Smith"],
            year=2024,
        ),
    )
    with patch("anypdf2md.backends.docling.DoclingBackend.convert", return_value=fake_doc):
        result = runner.invoke(
            app,
            [
                "convert",
                str(sample_minimal_pdf),
                "--output",
                str(tmp_path),
                "--backend",
                "docling",
                "--no-fetch-doi",
                "--html",
            ],
        )

    assert result.exit_code == 0
    html_file = tmp_path / "smith2024edge" / "smith2024edge.html"
    assert html_file.is_file()
    content = html_file.read_text(encoding="utf-8")
    assert "Edge Vision for Precision Livestock" in content
    assert "$a_1 + b_2$" in content
