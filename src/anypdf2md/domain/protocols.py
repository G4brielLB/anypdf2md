"""Segregated protocol interfaces (ISP & DIP) for pluggable pipeline stages."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from anypdf2md.domain.models import (
    ConversionResult,
    Document,
    Metadata,
    QualityIssue,
    ReviewEdit,
)


@runtime_checkable
class PdfBackend(Protocol):
    """Extracts a normalized Document from a local PDF file."""

    @property
    def name(self) -> str:
        """Unique backend identifier (e.g., 'pymupdf', 'docling', 'mineru', 'marker')."""
        ...

    def is_available(self) -> bool:
        """Return True if all runtime dependencies for this backend are installed."""
        ...

    def convert(self, pdf_path: Path) -> Document:
        """Convert a PDF file into a normalized Document."""
        ...


@runtime_checkable
class PreflightBackend(Protocol):
    """Optional for backends that have something to tell the user before a slow conversion."""

    def preflight(self, pdf_path: Path) -> list[str]:
        """Return short messages, such as a low memory warning. Must be fast and not fail."""
        ...


@runtime_checkable
class PostProcessor(Protocol):
    """Transforms or cleans a Document (headers/footers, sections, tables, equations)."""

    @property
    def name(self) -> str: ...

    def process(self, document: Document) -> Document: ...


@runtime_checkable
class MetadataExtractor(Protocol):
    """Extracts or enriches bibliographic metadata for a Document."""

    def extract(self, document: Document) -> Metadata: ...


@runtime_checkable
class CitekeyGenerator(Protocol):
    """Generates a deterministic citation key (e.g., Better BibTeX compatible)."""

    def generate(self, metadata: Metadata, source_pdf: Path) -> str: ...


@runtime_checkable
class CitekeyResolver(Protocol):
    """Resolves citekey collisions so different papers never share an output folder."""

    def resolve(
        self,
        citekey: str,
        metadata: Metadata,
        source_pdf: Path,
        output_root: Path,
    ) -> str: ...


@runtime_checkable
class PdfCompressor(Protocol):
    """Compresses a PDF file into a destination path without altering content fidelity."""

    def compress(self, source_pdf: Path, destination_pdf: Path) -> tuple[int, int]:
        """Compress source_pdf into destination_pdf; return (original_bytes, final_bytes)."""
        ...


@runtime_checkable
class QualityChecker(Protocol):
    """Inspects a converted Document and returns zero or more QualityIssue items."""

    @property
    def name(self) -> str: ...

    def check(self, document: Document) -> list[QualityIssue]: ...


@runtime_checkable
class LlmReviewer(Protocol):
    """Optional local-only LLM reviewer that fixes conversion errors on flagged pages."""

    def review(
        self,
        document: Document,
        issues: list[QualityIssue],
    ) -> tuple[Document, list[ReviewEdit]]: ...


@runtime_checkable
class NoteRenderer(Protocol):
    """Renders the Obsidian Markdown note, optionally preserving user-edited sections."""

    def render(
        self,
        document: Document,
        citekey: str,
        *,
        reviewed_by_llm: bool = False,
        existing_note_content: str | None = None,
    ) -> str: ...


@runtime_checkable
class HtmlRenderer(Protocol):
    """Renders a standalone semantic HTML view of the converted article."""

    def render(self, document: Document, citekey: str) -> str: ...


@runtime_checkable
class ArticleWriter(Protocol):
    """Persists the article bundle (.md, optional .html, figures/, pdf, meta.json, report)."""

    def write(
        self,
        document: Document,
        citekey: str,
        note_markdown: str,
        issues: list[QualityIssue],
        review_edits: list[ReviewEdit],
        *,
        reviewed_by_llm: bool = False,
        html_content: str | None = None,
        output_root: Path | None = None,
    ) -> ConversionResult: ...


@runtime_checkable
class NoteValidator(Protocol):
    """Inspects the rendered note before it is written."""

    def validate(self, note_markdown: str) -> list[QualityIssue]: ...


@runtime_checkable
class ReportRenderer(Protocol):
    """Renders the conversion report of a finished article."""

    def render(self, result: ConversionResult) -> str: ...
