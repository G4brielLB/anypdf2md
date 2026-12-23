"""Domain entities and protocol contracts (pure core, zero infrastructure coupling)."""

from anypdf2md.domain.models import (
    ConversionResult,
    Document,
    Figure,
    IssueSeverity,
    Metadata,
    Page,
    QualityIssue,
    ReviewEdit,
    Section,
    Table,
)
from anypdf2md.domain.protocols import (
    ArticleWriter,
    CitekeyGenerator,
    HtmlRenderer,
    LlmReviewer,
    MetadataExtractor,
    NoteRenderer,
    PdfBackend,
    PdfCompressor,
    PostProcessor,
    QualityChecker,
)

__all__ = [
    "ArticleWriter",
    "CitekeyGenerator",
    "ConversionResult",
    "Document",
    "Figure",
    "HtmlRenderer",
    "IssueSeverity",
    "LlmReviewer",
    "Metadata",
    "MetadataExtractor",
    "NoteRenderer",
    "Page",
    "PdfBackend",
    "PdfCompressor",
    "PostProcessor",
    "QualityChecker",
    "QualityIssue",
    "ReviewEdit",
    "Section",
    "Table",
]
