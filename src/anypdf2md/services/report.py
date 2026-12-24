"""Renders `conversion-report.md`: summary, issues, flagged pages, and LLM edits."""

from __future__ import annotations

from collections import Counter

from anypdf2md.domain.models import ConversionResult, IssueSeverity, QualityIssue, ReviewEdit
from anypdf2md.quality.review_policy import PageReviewPolicy

_SEVERITY_ORDER = (IssueSeverity.ERROR, IssueSeverity.WARNING, IssueSeverity.INFO)
_SNIPPET_LENGTH = 100


class MarkdownReportRenderer:
    """Turns a ConversionResult into a human- and agent-readable report."""

    def __init__(self, review_policy: PageReviewPolicy | None = None) -> None:
        self._review_policy = review_policy or PageReviewPolicy()

    def render(self, result: ConversionResult) -> str:
        lines = [
            f"# Conversion Report — `{result.citekey}`",
            "",
            "## Summary",
            *self._summary(result),
            "",
            "## Quality Warnings & Issues",
            *self._issues(result),
            "",
            "## Pages Flagged for Selective Review (`--review`)",
            *self._flagged_pages(result),
            "",
            "## LLM Review Changes",
            *self._review_edits(result.review_edits),
            "",
        ]
        return "\n".join(lines)

    @staticmethod
    def _summary(result: ConversionResult) -> list[str]:
        document = result.document
        counts = Counter(issue.severity for issue in result.issues)
        lines = [
            f"- **Source PDF**: `{document.source_pdf.name}`",
            f"- **Backend**: `{document.backend_name}`",
            f"- **Pages**: {document.page_count}",
            f"- **Figures extracted**: {len(document.figures)}",
            f"- **Tables detected**: {len(document.tables)}",
            f"- **Sections detected**: {len(document.sections)}",
            f"- **Elapsed time**: {document.elapsed_seconds:.2f}s",
            f"- **Quality issues**: {counts[IssueSeverity.ERROR]} error(s), "
            f"{counts[IssueSeverity.WARNING]} warning(s), {counts[IssueSeverity.INFO]} info",
            f"- **LLM reviewed**: {'yes' if result.reviewed_by_llm else 'no'}",
        ]
        original, final = result.pdf_original_bytes, result.pdf_final_bytes
        if original > 0 and final > 0:
            lines.append(
                f"- **PDF size**: {original / 1024:.1f} KB -> {final / 1024:.1f} KB "
                f"({(original - final) / original * 100.0:.1f}% saved)"
            )
        return lines

    @staticmethod
    def _issues(result: ConversionResult) -> list[str]:
        if not result.issues and not result.document.warnings:
            return ["No quality issues reported."]

        def _sort_key(issue: QualityIssue) -> tuple[int, float, str]:
            page = issue.page_number if issue.page_number is not None else float("inf")
            return _SEVERITY_ORDER.index(issue.severity), page, issue.code

        lines = [f"- **[warning]** `backend`: {text}" for text in result.document.warnings]
        for issue in sorted(result.issues, key=_sort_key):
            checker_tag = f" ({issue.checker})" if issue.checker else ""
            lines.append(
                f"- **[{issue.severity.value}]** {_page_ref(issue.page_number)} — "
                f"`{issue.code}`{checker_tag}: {issue.message}"
            )
        return lines

    def _flagged_pages(self, result: ConversionResult) -> list[str]:
        flagged = self._review_policy.flagged_pages(result.document, result.issues)
        if not flagged:
            return ["No pages flagged (all pages are high-confidence prose)."]
        return [
            "| Page | Chars | Confidence | Reasons |",
            "|---:|---:|---:|---|",
            *(
                f"| {page.page_number} | {page.char_count} | {page.confidence:.2f} | "
                f"{', '.join(reasons)} |"
                for page, reasons in flagged
            ),
        ]

    @staticmethod
    def _review_edits(edits: list[ReviewEdit]) -> list[str]:
        if not edits:
            return ["No LLM review edits applied."]
        lines: list[str] = []
        for edit in edits:
            before = edit.before.replace("\n", " ").strip()[:_SNIPPET_LENGTH]
            after = edit.after.replace("\n", " ").strip()[:_SNIPPET_LENGTH]
            diff = f" (`{before}` -> `{after}`)" if before or after else ""
            lines.append(
                f"- **{_page_ref(edit.page_number)} — `{edit.field_or_section}`**: "
                f"{edit.reason}{diff}"
            )
        return lines


def _page_ref(page_number: int | None) -> str:
    return f"Page {page_number}" if page_number is not None else "Global"
