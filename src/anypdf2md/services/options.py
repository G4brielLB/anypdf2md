"""Per-run choices made in the CLI or the Web UI, applied on top of the configuration file."""

from __future__ import annotations

from dataclasses import dataclass

from anypdf2md.config.settings import AppConfig, DocumentType, NoteMode, PdfAction


@dataclass(frozen=True, slots=True)
class ConversionOptions:
    """`None` always means "keep what the configuration file says"."""

    backend: str | None = None
    mode: NoteMode | None = None
    document_type: DocumentType | None = None
    page_markers: bool | None = None
    pdf_action: PdfAction | None = None
    compress_pdf: bool | None = None
    export_html: bool | None = None
    fetch_doi: bool | None = None
    review: bool | None = None
    llm_model: str | None = None

    def apply_to(self, config: AppConfig) -> AppConfig:
        """Return a copy of the configuration with these choices applied."""
        updated = config.model_copy(deep=True)
        conversion = updated.conversion
        if self.backend is not None:
            conversion.backend = self.backend
            # An explicit choice must never turn into another backend without notice
            conversion.fallback_backends = []
        if self.mode is not None:
            conversion.default_mode = self.mode
        if self.document_type is not None:
            conversion.document_type = self.document_type
        if self.page_markers is not None:
            conversion.page_markers = self.page_markers
        if self.pdf_action is not None:
            conversion.pdf_action = self.pdf_action
        if self.compress_pdf is not None:
            conversion.compress_pdf = self.compress_pdf
        if self.export_html is not None:
            conversion.export_html = self.export_html
        if self.fetch_doi is not None:
            updated.metadata.fetch_doi = self.fetch_doi
        if self.review is not None:
            updated.llm.enabled = self.review
        if self.llm_model is not None:
            updated.llm.model = self.llm_model
        return updated
