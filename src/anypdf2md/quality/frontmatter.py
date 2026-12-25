"""Validates bibliographic metadata completeness and rendered YAML frontmatter syntax."""

from __future__ import annotations

import re

import yaml

from anypdf2md.domain.models import Document, IssueSeverity, QualityIssue

_DOI_STRICT_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_REQUIRED_FRONTMATTER_KEYS: tuple[str, ...] = ("type", "citekey", "title")


class FrontmatterQualityChecker:
    """Checks that metadata required for Obsidian Dataview frontmatter is complete and valid."""

    def __init__(self, *, require_bibliography: bool = True) -> None:
        self._require_bibliography = require_bibliography

    @property
    def name(self) -> str:
        return "frontmatter"

    def check(self, document: Document) -> list[QualityIssue]:
        issues: list[QualityIssue] = []
        meta = document.metadata

        if not meta.title.strip():
            issues.append(
                QualityIssue(
                    code="MISSING_TITLE",
                    message="Document title could not be extracted.",
                    severity=IssueSeverity.ERROR,
                    page_number=1,
                    checker=self.name,
                )
            )
        elif meta.title.strip() == document.source_pdf.stem:
            issues.append(
                QualityIssue(
                    code="FALLBACK_FILENAME_TITLE",
                    message="Title fell back to the PDF filename; verify metadata.",
                    severity=IssueSeverity.INFO,
                    page_number=1,
                    checker=self.name,
                )
            )

        if self._require_bibliography and not meta.authors:
            issues.append(
                QualityIssue(
                    code="MISSING_AUTHORS",
                    message="No author names could be extracted for frontmatter/citekey.",
                    severity=IssueSeverity.WARNING,
                    page_number=1,
                    checker=self.name,
                )
            )

        if self._require_bibliography and meta.year is None:
            issues.append(
                QualityIssue(
                    code="MISSING_YEAR",
                    message="Publication year could not be determined.",
                    severity=IssueSeverity.INFO,
                    page_number=1,
                    checker=self.name,
                )
            )

        if self._require_bibliography and meta.year is not None and meta.year_is_guess:
            issues.append(
                QualityIssue(
                    code="YEAR_FROM_FILE_DATE",
                    message=(
                        f"Year {meta.year} is only the creation date of the PDF file; "
                        "check the publication year."
                    ),
                    severity=IssueSeverity.WARNING,
                    page_number=1,
                    checker=self.name,
                )
            )

        if meta.doi.strip() and not _DOI_STRICT_RE.match(meta.doi.strip()):
            issues.append(
                QualityIssue(
                    code="INVALID_DOI_FORMAT",
                    message=(
                        f"Extracted DOI '{meta.doi.strip()}' does not match standard DOI syntax."
                    ),
                    severity=IssueSeverity.WARNING,
                    page_number=1,
                    checker=self.name,
                )
            )

        return issues


class FrontmatterNoteValidator:
    """Verifies the YAML frontmatter of the note that is about to be written."""

    def validate(self, note_markdown: str) -> list[QualityIssue]:
        return validate_rendered_frontmatter(note_markdown)


def validate_rendered_frontmatter(note_markdown: str) -> list[QualityIssue]:
    """Verify that the rendered Obsidian note starts with valid, parseable YAML frontmatter."""
    if not note_markdown.startswith("---\n"):
        return [
            QualityIssue(
                code="INVALID_FRONTMATTER_DELIMITERS",
                message="Rendered note is missing opening YAML frontmatter delimiter '---'.",
                severity=IssueSeverity.ERROR,
                page_number=1,
                checker="frontmatter",
            )
        ]

    parts = note_markdown.split("\n---\n", maxsplit=1)
    if len(parts) < 2:
        return [
            QualityIssue(
                code="INVALID_FRONTMATTER_DELIMITERS",
                message="Rendered note is missing closing YAML frontmatter delimiter '---'.",
                severity=IssueSeverity.ERROR,
                page_number=1,
                checker="frontmatter",
            )
        ]

    raw_yaml = parts[0][4:]
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        return [
            QualityIssue(
                code="INVALID_FRONTMATTER_YAML",
                message=f"Rendered YAML frontmatter failed to parse: {exc}",
                severity=IssueSeverity.ERROR,
                page_number=1,
                checker="frontmatter",
            )
        ]

    if not isinstance(parsed, dict):
        return [
            QualityIssue(
                code="INVALID_FRONTMATTER_YAML",
                message="Rendered YAML frontmatter did not parse to a mapping.",
                severity=IssueSeverity.ERROR,
                page_number=1,
                checker="frontmatter",
            )
        ]

    issues: list[QualityIssue] = []
    for key in _REQUIRED_FRONTMATTER_KEYS:
        if not parsed.get(key):
            issues.append(
                QualityIssue(
                    code="FRONTMATTER_MISSING_KEY",
                    message=f"Rendered frontmatter is missing required field '{key}'.",
                    severity=IssueSeverity.ERROR,
                    page_number=1,
                    checker="frontmatter",
                )
            )
    return issues
