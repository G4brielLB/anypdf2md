"""Core domain models for anypdf2md."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class IssueSeverity(StrEnum):
    """Severity levels for conversion quality issues."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(slots=True)
class Metadata:
    """Structured bibliographic metadata extracted from a PDF or external DOI lookup."""

    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    year_is_guess: bool = False  # Only the creation date of the PDF file
    journal: str = ""
    doi: str = ""
    url: str = ""
    abstract: str = ""
    keywords: list[str] = field(default_factory=list)
    language: str = ""
    zotero_key: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize metadata to a JSON-compatible dictionary."""
        return {
            "title": self.title,
            "authors": list(self.authors),
            "year": self.year,
            "year_is_guess": self.year_is_guess,
            "journal": self.journal,
            "doi": self.doi,
            "url": self.url,
            "abstract": self.abstract,
            "keywords": list(self.keywords),
            "language": self.language,
            "zotero_key": self.zotero_key,
            "extra": dict(self.extra),
        }


@dataclass(slots=True)
class Figure:
    """An extracted image/figure linked to its source page and caption."""

    figure_id: str
    page_number: int
    filename: str
    image_bytes: bytes = b""
    caption: str = ""
    width: int = 0
    height: int = 0


@dataclass(slots=True)
class Table:
    """An extracted table in Markdown and/or HTML (for merged cells)."""

    table_id: str
    page_number: int
    markdown: str = ""
    html: str = ""
    caption: str = ""
    has_merged_cells: bool = False
    row_count: int = 0
    col_count: int = 0


@dataclass(slots=True)
class Section:
    """A logical heading/section detected within the document."""

    title: str
    level: int
    page_number: int


@dataclass(slots=True)
class Page:
    """Single-page representation used for quality checks and selective LLM review."""

    page_number: int
    markdown: str
    confidence: float = 1.0
    has_tables: bool = False
    has_figures: bool = False
    has_equations: bool = False
    column_count: int = 1
    char_count: int = 0


@dataclass(slots=True)
class QualityIssue:
    """A detected conversion issue reported in conversion-report.md."""

    code: str
    message: str
    severity: IssueSeverity = IssueSeverity.WARNING
    page_number: int | None = None
    checker: str = ""


@dataclass(slots=True)
class ReviewEdit:
    """An auditable edit performed by the local LLM reviewer (Phase 5)."""

    page_number: int | None
    field_or_section: str
    reason: str
    before: str
    after: str


@dataclass(slots=True)
class Document:
    """Normalized intermediate representation produced by any PdfBackend."""

    source_pdf: Path
    backend_name: str
    markdown: str
    pages: list[Page] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    metadata: Metadata = field(default_factory=Metadata)
    warnings: list[str] = field(default_factory=list)
    elapsed_seconds: float = 0.0
    # Offset in `markdown` where each page starts; only filled when the backend reports it exactly
    page_starts: dict[int, int] = field(default_factory=dict)
    # Pages without text of their own because it finishes a paragraph of the page before
    continued_pages: set[int] = field(default_factory=set)
    # Hash of the PDF before the conversion, to notice that it was replaced meanwhile
    source_sha256: str = ""

    @property
    def page_count(self) -> int:
        return len(self.pages)


@dataclass(slots=True)
class ConversionResult:
    """Final output artifact summary produced by ConversionPipeline."""

    citekey: str
    document: Document
    output_dir: Path
    note_path: Path
    meta_path: Path
    report_path: Path
    html_path: Path | None = None
    pdf_path: Path | None = None
    figures_dir: Path | None = None
    issues: list[QualityIssue] = field(default_factory=list)
    review_edits: list[ReviewEdit] = field(default_factory=list)
    reviewed_by_llm: bool = False
    pdf_original_bytes: int = 0
    pdf_final_bytes: int = 0
    notices: list[str] = field(default_factory=list)

    def severity_counts(self) -> Counter[IssueSeverity]:
        """Count quality issues, plus the warnings raised during the conversion itself."""
        counts = Counter(issue.severity for issue in self.issues)
        counts[IssueSeverity.WARNING] += len(self.document.warnings)
        return counts
