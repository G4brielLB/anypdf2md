"""The terminal, JSON, and report must agree on how many warnings there are."""

from __future__ import annotations

from pathlib import Path

from anypdf2md.domain.models import ConversionResult, Document, IssueSeverity, QualityIssue
from anypdf2md.services.outcome import ConversionOutcome
from anypdf2md.services.report import MarkdownReportRenderer


def test_conversion_warnings_are_counted_with_quality_issues() -> None:
    document = Document(source_pdf=Path("a.pdf"), backend_name="mineru", markdown="Text")
    document.warnings = ["Page 1: text was recovered."]
    result = ConversionResult(
        citekey="a",
        document=document,
        output_dir=Path("a"),
        note_path=Path("a.md"),
        meta_path=Path("meta.json"),
        report_path=Path("report.md"),
        issues=[QualityIssue(code="X", message="x", severity=IssueSeverity.WARNING)],
    )
    outcome = ConversionOutcome(filename="a.pdf")
    outcome.record(lambda: result)
    assert outcome.warnings == 2
    assert "0 error(s), 2 warning(s), 0 info" in MarkdownReportRenderer().render(result)
