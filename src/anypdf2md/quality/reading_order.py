"""Checks reading order anomalies, low-text pages, undecoded formulas, and broken artifacts."""

from __future__ import annotations

import itertools
import re

from anypdf2md.domain.models import Document, IssueSeverity, QualityIssue
from anypdf2md.pdf_pages import is_blank_page

_TOP_SECTION_NUM_RE = re.compile(r"^(\d+)(?:\.)?\s+\S")
_BROKEN_HYPHEN_INTERRUPTION_RE = re.compile(
    r"[A-Za-z]{2,}-\s*\n\n(?:<table\b|\|[^\n]+\||!\[[^\]]*\]\(|#{1,6}\s+)",
    re.IGNORECASE,
)


class ReadingOrderChecker:
    """Detects reading-order breaks, low-confidence pages, and unresolved extraction markers."""

    @property
    def name(self) -> str:
        return "reading-order"

    def check(self, document: Document) -> list[QualityIssue]:
        issues: list[QualityIssue] = []

        if not document.markdown.strip():
            issues.append(
                QualityIssue(
                    code="EMPTY_DOCUMENT",
                    message="Converted Markdown output is completely empty.",
                    severity=IssueSeverity.ERROR,
                    page_number=1,
                    checker=self.name,
                )
            )
            return issues

        # Per-page checks
        for page in document.pages:
            md = page.markdown
            if (
                document.page_count > 1
                and page.char_count < 80
                and page.page_number not in document.continued_pages
                and not is_blank_page(document.source_pdf, page.page_number)
            ):
                page.confidence = min(page.confidence, 0.3)
                issues.append(
                    QualityIssue(
                        code="LOW_TEXT_PAGE",
                        message=(
                            f"Very low text extracted ({page.char_count} chars); "
                            "page may be scanned, image-only, or truncated."
                        ),
                        severity=IssueSeverity.WARNING,
                        page_number=page.page_number,
                        checker=self.name,
                    )
                )

            if _BROKEN_HYPHEN_INTERRUPTION_RE.search(md):
                page.confidence = min(page.confidence, 0.6)
                issues.append(
                    QualityIssue(
                        code="BROKEN_HYPHEN_INTERRUPTION",
                        message=(
                            "Hyphenated word appears interrupted by a table, figure, or heading "
                            "(possible two-column reading-order interruption)."
                        ),
                        severity=IssueSeverity.WARNING,
                        page_number=page.page_number,
                        checker=self.name,
                    )
                )

            undecoded = md.count("<!-- formula-not-decoded -->")
            if undecoded > 0:
                page.confidence = min(page.confidence, 0.5)
                issues.append(
                    QualityIssue(
                        code="UNDECODED_FORMULA",
                        message=f"{undecoded} formula(s) were not decoded to LaTeX.",
                        severity=IssueSeverity.WARNING,
                        page_number=page.page_number,
                        checker=self.name,
                    )
                )

            unlinked_imgs = md.count("<!-- image -->")
            if unlinked_imgs > 0:
                page.confidence = min(page.confidence, 0.6)
                issues.append(
                    QualityIssue(
                        code="UNLINKED_IMAGE_PLACEHOLDER",
                        message=f"{unlinked_imgs} image placeholder(s) were not linked to files.",
                        severity=IssueSeverity.WARNING,
                        page_number=page.page_number,
                        checker=self.name,
                    )
                )

            corrupted_count = md.count("\ufffd")
            if corrupted_count > 0:
                page.confidence = min(page.confidence, 0.55)
                issues.append(
                    QualityIssue(
                        code="CORRUPTED_UNICODE_CHAR",
                        message=(
                            f"Found {corrupted_count} replacement character(s) (U+FFFD); "
                            "special symbols may have been lost."
                        ),
                        severity=IssueSeverity.WARNING,
                        page_number=page.page_number,
                        checker=self.name,
                    )
                )

        # Document-level numbered top section order check
        seen_top_numbers: list[tuple[int, int, str]] = []
        for sec in document.sections:
            if sec.level != 2:
                continue
            match = _TOP_SECTION_NUM_RE.match(sec.title)
            if match:
                seen_top_numbers.append((int(match.group(1)), sec.page_number, sec.title))

        for prev, curr in itertools.pairwise(seen_top_numbers):
            prev_num, _, prev_title = prev
            curr_num, curr_page, curr_title = curr
            if curr_num < prev_num:
                issues.append(
                    QualityIssue(
                        code="SECTION_ORDER_ANOMALY",
                        message=(
                            f"Section '{curr_title}' appears after '{prev_title}' "
                            "(numbered section out of order)."
                        ),
                        severity=IssueSeverity.WARNING,
                        page_number=curr_page,
                        checker=self.name,
                    )
                )
            elif curr_num > prev_num + 2:
                issues.append(
                    QualityIssue(
                        code="SECTION_NUMBER_GAP",
                        message=(
                            f"Large section numbering jump from '{prev_title}' to '{curr_title}' "
                            "(possible missing section heading)."
                        ),
                        severity=IssueSeverity.INFO,
                        page_number=curr_page,
                        checker=self.name,
                    )
                )

        return issues
