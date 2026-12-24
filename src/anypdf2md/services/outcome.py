"""Serializable outcome of one PDF, shared by `convert --json` and the Web UI."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from anypdf2md.domain.models import ConversionResult, IssueSeverity


class OutcomeStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


@dataclass(slots=True)
class ConversionOutcome:
    """Flat summary of a conversion; paths are empty strings when a file was not produced."""

    filename: str
    source_pdf: str = ""
    status: OutcomeStatus = OutcomeStatus.PENDING
    citekey: str = ""
    title: str = ""
    backend: str = ""
    pages: int = 0
    tables: int = 0
    figures: int = 0
    errors: int = 0
    warnings: int = 0
    review_edits: int = 0
    elapsed_seconds: float = 0.0
    output_dir: str = ""
    note_path: str = ""
    html_path: str = ""
    meta_path: str = ""
    report_path: str = ""
    pdf_path: str = ""
    error_message: str = ""
    notices: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def record(self, convert: Callable[[], ConversionResult]) -> ConversionResult | None:
        """Run one conversion, so a failing PDF never interrupts the rest of a batch."""
        self.status = OutcomeStatus.RUNNING
        try:
            result = convert()
        except Exception as exc:
            self.status = OutcomeStatus.ERROR
            self.error_message = str(exc) or type(exc).__name__
            return None
        self._fill(result)
        self.status = OutcomeStatus.DONE
        return result

    def _fill(self, result: ConversionResult) -> None:
        def _text(path: Path | None) -> str:
            return str(path) if path is not None else ""

        severities = Counter(issue.severity for issue in result.issues)
        document = result.document
        self.citekey = result.citekey
        self.title = document.metadata.title
        self.backend = document.backend_name
        self.pages = document.page_count
        self.tables = len(document.tables)
        self.figures = len(document.figures)
        self.errors = severities[IssueSeverity.ERROR]
        self.warnings = severities[IssueSeverity.WARNING]
        self.review_edits = len(result.review_edits)
        self.elapsed_seconds = round(document.elapsed_seconds, 2)
        self.output_dir = _text(result.output_dir)
        self.note_path = _text(result.note_path)
        self.html_path = _text(result.html_path)
        self.meta_path = _text(result.meta_path)
        self.report_path = _text(result.report_path)
        self.pdf_path = _text(result.pdf_path)
        self.notices = list(result.notices)
