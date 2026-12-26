"""Unit and regression tests for Phase 4 QualityCheckers and conversion-report.md."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.config.settings import AppConfig
from anypdf2md.domain.models import (
    Document,
    Figure,
    IssueSeverity,
    Metadata,
    Page,
    Section,
    Table,
)
from anypdf2md.quality import (
    FigureCaptionChecker,
    FrontmatterQualityChecker,
    ReadingOrderChecker,
    ReferencesChecker,
    TableQualityChecker,
    validate_rendered_frontmatter,
)
from anypdf2md.services.writer import FilesystemArticleWriter


def test_reading_order_checker_flags_broken_hyphen_undecoded_formula_and_order() -> None:
    p1 = Page(
        page_number=1,
        markdown="## 3. Methods\n\nFocused on precise ob-\n\n<table><tr><td>1</td></tr></table>",
        char_count=75,
        has_tables=True,
    )
    p2 = Page(
        page_number=2,
        markdown="## 2. Related Work\n\n<!-- formula-not-decoded -->\n\nBad char \ufffd here.",
        char_count=90,
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="docling",
        markdown=f"{p1.markdown}\n\n{p2.markdown}",
        pages=[p1, p2],
        sections=[
            Section(title="3. Methods", level=2, page_number=1),
            Section(title="2. Related Work", level=2, page_number=2),
        ],
    )

    issues = ReadingOrderChecker().check(doc)
    codes_by_page = {(i.code, i.page_number) for i in issues}
    assert ("LOW_TEXT_PAGE", 1) in codes_by_page
    assert ("BROKEN_HYPHEN_INTERRUPTION", 1) in codes_by_page
    assert ("UNDECODED_FORMULA", 2) in codes_by_page
    assert ("CORRUPTED_UNICODE_CHAR", 2) in codes_by_page
    assert ("SECTION_ORDER_ANOMALY", 2) in codes_by_page
    assert p1.confidence < 0.85
    assert p2.confidence < 0.85


def test_table_checker_validates_markdown_and_complex_html_tables() -> None:
    good_md = Table(
        table_id="table_1",
        page_number=2,
        markdown="| A | B | C |\n|---|---|---|\n| 1 | 2 | 3 |",
    )
    bad_md = Table(
        table_id="table_2",
        page_number=4,
        markdown="| A | B | C |\n|---|---|\n| 1 | 2 |",
    )
    good_html = Table(
        table_id="table_3",
        page_number=3,
        html=(
            '<table><tr><td rowspan="2">Dataset</td><td colspan="2">Stats</td></tr>'
            "<tr><td>Min</td><td>Max</td></tr>"
            "<tr><td>ACOD</td><td>1</td><td>10</td></tr></table>"
        ),
        has_merged_cells=True,
    )
    bad_html = Table(
        table_id="table_4",
        page_number=5,
        html=(
            '<table><tr><td colspan="2">Header</td></tr>'
            "<tr><td>1</td><td>2</td><td>3</td></tr>"
            "<tr><td>\ufffd</td><td>x</td><td>y</td></tr></table>"
        ),
        has_merged_cells=True,
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="body",
        tables=[good_md, bad_md, good_html, bad_html],
    )

    issues = TableQualityChecker().check(doc)
    codes_by_page = {(i.code, i.page_number) for i in issues}
    assert ("TABLE_COLUMN_MISMATCH", 4) in codes_by_page
    assert ("HTML_TABLE_COLUMN_MISMATCH", 5) in codes_by_page
    assert ("TABLE_CORRUPTED_CHAR", 5) in codes_by_page
    # Valid tables on pages 2 and 3 should produce zero issues
    assert all(i.page_number not in {2, 3} for i in issues)


def test_figure_caption_checker_detects_missing_figure_and_broken_link() -> None:
    p1 = Page(
        page_number=1,
        markdown=(
            "![Figure 1. Overview](figures/fig_001.webp)\n\n"
            "Figure 1. Overview of the model.\n\n"
            "Figure 2. Missing figure diagram.\n\n"
            "![](figures/missing_fig.png)"
        ),
        has_figures=True,
    )
    fig1 = Figure(
        figure_id="fig_001",
        page_number=1,
        filename="fig_001.webp",
        image_bytes=b"webpdata",
        caption="Figure 1. Overview of the model.",
    )
    doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown=p1.markdown,
        pages=[p1],
        figures=[fig1],
    )

    issues = FigureCaptionChecker().check(doc)
    codes = {i.code for i in issues}
    assert "FIGURE_COUNT_MISMATCH" in codes
    assert "BROKEN_FIGURE_LINK" in codes


def test_references_checker_flags_missing_and_sparse_references() -> None:
    no_ref_doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="## 1. Introduction\n\nBody text.",
        pages=[Page(page_number=i, markdown="body") for i in range(1, 5)],
    )
    issues_missing = ReferencesChecker().check(no_ref_doc)
    assert any(
        i.code == "MISSING_REFERENCES_SECTION" and i.page_number == 4 for i in issues_missing
    )

    sparse_doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="## References\n\n[1] Only one reference.",
        pages=[Page(page_number=1, markdown="body"), Page(page_number=2, markdown="ref")],
        sections=[Section(title="References", level=2, page_number=2)],
    )
    issues_sparse = ReferencesChecker().check(sparse_doc)
    assert any(i.code == "SPARSE_REFERENCES" and i.page_number == 2 for i in issues_sparse)

    good_doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="## References\n\n[1] A.\n\n[2] B.\n\n[3] C.\n",
        pages=[Page(page_number=1, markdown="body")],
    )
    assert ReferencesChecker().check(good_doc) == []


def test_frontmatter_checker_and_yaml_validator() -> None:
    bad_meta_doc = Document(
        source_pdf=Path("paper.pdf"),
        backend_name="mineru",
        markdown="body",
        metadata=Metadata(title="", authors=[], year=None, doi="not-a-doi"),
    )
    meta_issues = FrontmatterQualityChecker().check(bad_meta_doc)
    meta_codes = {i.code for i in meta_issues}
    assert {"MISSING_TITLE", "MISSING_AUTHORS", "MISSING_YEAR", "INVALID_DOI_FORMAT"} <= meta_codes

    valid_note = (
        "---\ntype: article\ncitekey: doe2024test\ntitle: Test\nstatus: a-ler\n---\n# Test\n"
    )
    assert validate_rendered_frontmatter(valid_note) == []

    broken_yaml_note = "---\ntitle: [unclosed\n---\n# Test\n"
    yaml_issues = validate_rendered_frontmatter(broken_yaml_note)
    assert any(i.code == "INVALID_FRONTMATTER_YAML" for i in yaml_issues)


def test_conversion_report_lists_issues_by_page_and_flagged_review_pages(
    sample_minimal_pdf: Path,
    tmp_path: Path,
) -> None:
    doc = Document(
        source_pdf=sample_minimal_pdf,
        backend_name="mineru",
        markdown="Body",
        pages=[
            Page(page_number=1, markdown="Prose only", char_count=500, confidence=1.0),
            Page(
                page_number=2,
                markdown="Table here",
                char_count=400,
                confidence=0.6,
                has_tables=True,
                has_figures=True,
            ),
        ],
        metadata=Metadata(title="Test Paper", authors=["Doe, Jane"], year=2024),
    )
    issues = ReadingOrderChecker().check(doc)
    issues.append(
        TableQualityChecker().check(
            Document(
                source_pdf=sample_minimal_pdf,
                backend_name="mineru",
                markdown="",
                tables=[
                    Table(table_id="table_1", page_number=2, markdown="| a | b |\n|---|\n| 1 |")
                ],
            )
        )[0]
    )

    writer = FilesystemArticleWriter(AppConfig())
    result = writer.write(
        document=doc,
        citekey="doe2024test",
        note_markdown="---\ntype: article\ncitekey: doe2024test\ntitle: Test\nstatus: a-ler\n---\n",
        issues=issues,
        review_edits=[],
        output_root=tmp_path,
    )
    report = result.report_path.read_text(encoding="utf-8")
    assert "## Quality Warnings & Issues" in report
    assert "Page 2 — `TABLE_COLUMN_MISMATCH`" in report
    assert "## Pages Flagged for Selective Review (`--review`)" in report
    assert "| 2 | 400 | 0.60 | tables, figures, low-confidence (0.60), 1 issue(s) |" in report
    assert any(i.severity == IssueSeverity.ERROR for i in result.issues)


def test_table_with_one_column_is_valid() -> None:
    table = Table(table_id="table_1", page_number=1, markdown="| Steps |\n|---|\n| Read |")
    doc = Document(
        source_pdf=Path("paper.pdf"), backend_name="mineru", markdown="body", tables=[table]
    )
    assert TableQualityChecker().check(doc) == []
