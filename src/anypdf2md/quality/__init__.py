"""Modular quality checkers implementing domain.protocols.QualityChecker (SRP/OCP)."""

from anypdf2md.quality.figures import FigureCaptionChecker
from anypdf2md.quality.frontmatter import (
    FrontmatterNoteValidator,
    FrontmatterQualityChecker,
    validate_rendered_frontmatter,
)
from anypdf2md.quality.reading_order import ReadingOrderChecker
from anypdf2md.quality.references import ReferencesChecker
from anypdf2md.quality.review_policy import PageReviewPolicy
from anypdf2md.quality.tables import TableQualityChecker

__all__ = [
    "FigureCaptionChecker",
    "FrontmatterNoteValidator",
    "FrontmatterQualityChecker",
    "PageReviewPolicy",
    "ReadingOrderChecker",
    "ReferencesChecker",
    "TableQualityChecker",
    "validate_rendered_frontmatter",
]
