"""Validates presence and completeness of the References / Bibliography section."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document, IssueSeverity, QualityIssue

_REF_HEADING_RE = re.compile(
    r"^(#{1,4})\s+(?:\d+\.?\s+)?(?:References|Bibliography|Referências|Works\s+Cited)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_REF_ENTRY_RE = re.compile(
    r"^(?:\[\d+\]|\d+\.\s+\S|[-*]\s+\S|[A-ZÀ-Ö][A-Za-zÀ-ÖØ-öø-ÿ'-]+,\s+[A-Z]\.)",
    re.MULTILINE,
)


class ReferencesChecker:
    """Verifies that academic papers preserve their References section and entries."""

    @property
    def name(self) -> str:
        return "references"

    def check(self, document: Document) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        match = _REF_HEADING_RE.search(document.markdown)

        if match is None:
            if document.page_count >= 3:
                issues.append(
                    QualityIssue(
                        code="MISSING_REFERENCES_SECTION",
                        message=(
                            "No 'References' / 'Bibliography' heading detected in a "
                            f"{document.page_count}-page document."
                        ),
                        severity=IssueSeverity.WARNING,
                        page_number=document.page_count,
                        checker=self.name,
                    )
                )
            return issues

        ref_page = self._find_section_page(document, match.group(0).lstrip("# ").strip())
        ref_body = document.markdown[match.end() :]
        # Stop if an Appendix heading follows References
        next_heading = re.search(r"\n#{1,3}\s+(?:Appendix|Supplementary)", ref_body, re.IGNORECASE)
        if next_heading:
            ref_body = ref_body[: next_heading.start()]

        entry_count = len(_REF_ENTRY_RE.findall(ref_body))
        if entry_count == 0:
            # Fallback: count non-empty paragraphs in references block
            entry_count = len([p for p in ref_body.split("\n\n") if len(p.strip()) > 25])

        if entry_count < 3:
            issues.append(
                QualityIssue(
                    code="SPARSE_REFERENCES",
                    message=(
                        f"References section detected, but only {entry_count} entry/entries "
                        "were parsed (possible truncation)."
                    ),
                    severity=IssueSeverity.WARNING,
                    page_number=ref_page,
                    checker=self.name,
                )
            )
        return issues

    @staticmethod
    def _find_section_page(document: Document, title: str) -> int:
        lower = title.lower()
        for sec in document.sections:
            if sec.title.strip().lower() == lower:
                return sec.page_number
        return max(document.page_count, 1)
