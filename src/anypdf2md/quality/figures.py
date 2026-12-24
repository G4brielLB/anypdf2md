"""Validates extracted figures against detected figure captions and Markdown links."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document, IssueSeverity, QualityIssue

_CAPTION_LINE_RE = re.compile(
    r"^(?:\*\*|__)?(?:Figure|Fig\.?|Figura|FIG\.?)\s*(\d+(?:[.-]\d+)*)[A-Za-z]?"
    r"(?:[\.:\u2014\u2013-]\s*|\s+)\S+",
    re.IGNORECASE | re.MULTILINE,
)
_FIGURE_LINK_RE = re.compile(r"!\[[^\]]*\]\(figures/([^)]+)\)")


class FigureCaptionChecker:
    """Compares extracted figure assets against figure captions and Markdown links."""

    def __init__(self, *, require_captions: bool = True) -> None:
        self._require_captions = require_captions

    @property
    def name(self) -> str:
        return "figure-captions"

    def check(self, document: Document) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        caption_pages: dict[str, int] = {}

        if document.pages:
            for page in document.pages:
                for match in _CAPTION_LINE_RE.finditer(page.markdown):
                    fig_num = match.group(1)
                    caption_pages.setdefault(fig_num, page.page_number)
        else:
            for match in _CAPTION_LINE_RE.finditer(document.markdown):
                fig_num = match.group(1)
                caption_pages.setdefault(fig_num, 1)

        extracted_count = len(document.figures)
        caption_count = len(caption_pages)

        if caption_count > 0 and extracted_count < caption_count:
            first_page = min(caption_pages.values())
            issues.append(
                QualityIssue(
                    code="FIGURE_COUNT_MISMATCH",
                    message=(
                        f"Detected {caption_count} figure caption(s) (numbers "
                        f"{', '.join(caption_pages)}) but only {extracted_count} figure "
                        "image(s) were extracted."
                    ),
                    severity=IssueSeverity.WARNING,
                    page_number=first_page,
                    checker=self.name,
                )
            )
        elif self._require_captions and caption_count > 0 and extracted_count > caption_count:
            issues.append(
                QualityIssue(
                    code="EXTRA_FIGURES_EXTRACTED",
                    message=(
                        f"Extracted {extracted_count} image(s) for {caption_count} detected "
                        "figure caption(s) (may include logos, decorative graphics, or sub-panels)."
                    ),
                    severity=IssueSeverity.INFO,
                    page_number=document.figures[0].page_number if document.figures else 1,
                    checker=self.name,
                )
            )

        known_filenames = {fig.filename for fig in document.figures}
        for fig in document.figures:
            if not fig.image_bytes:
                issues.append(
                    QualityIssue(
                        code="FIGURE_EMPTY_IMAGE",
                        message=f"Figure '{fig.filename}' has empty image payload.",
                        severity=IssueSeverity.ERROR,
                        page_number=fig.page_number,
                        checker=self.name,
                    )
                )
            if self._require_captions and not fig.caption.strip():
                issues.append(
                    QualityIssue(
                        code="FIGURE_MISSING_CAPTION",
                        message=f"Figure '{fig.filename}' has no linked caption.",
                        severity=IssueSeverity.INFO,
                        page_number=fig.page_number,
                        checker=self.name,
                    )
                )

        # Check for broken local figure links in Markdown
        for page in document.pages:
            for link_match in _FIGURE_LINK_RE.finditer(page.markdown):
                target = link_match.group(1).strip()
                if target not in known_filenames:
                    issues.append(
                        QualityIssue(
                            code="BROKEN_FIGURE_LINK",
                            message=f"Markdown references missing figure file 'figures/{target}'.",
                            severity=IssueSeverity.ERROR,
                            page_number=page.page_number,
                            checker=self.name,
                        )
                    )

        return issues
