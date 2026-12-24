"""Single rule deciding which pages deserve a second look (report and `--review`)."""

from __future__ import annotations

from collections import Counter

from anypdf2md.config.settings import QualityConfig
from anypdf2md.domain.models import Document, IssueSeverity, Page, QualityIssue


class PageReviewPolicy:
    """Flags pages with tables, figures, low confidence, or non-informational issues."""

    def __init__(self, config: QualityConfig | None = None) -> None:
        self._config = config or QualityConfig()

    def flagged_pages(
        self, document: Document, issues: list[QualityIssue]
    ) -> list[tuple[Page, list[str]]]:
        """Return each flagged page with the reasons, in page order."""
        issue_counts = Counter(
            issue.page_number
            for issue in issues
            if issue.page_number is not None and issue.severity != IssueSeverity.INFO
        )
        flagged: list[tuple[Page, list[str]]] = []
        for page in document.pages:
            reasons: list[str] = []
            if page.has_tables:
                reasons.append("tables")
            if page.has_figures:
                reasons.append("figures")
            if page.confidence < self._config.low_confidence_threshold:
                reasons.append(f"low-confidence ({page.confidence:.2f})")
            if issue_counts[page.page_number]:
                reasons.append(f"{issue_counts[page.page_number]} issue(s)")
            if reasons:
                flagged.append((page, reasons))
        return flagged
