"""Docling PDF backend with layout analysis, structured tables, figures, OCR, and LaTeX."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from anypdf2md.backends.ligatures import with_right_ligatures
from anypdf2md.backends.worker_process import WorkerProcess
from anypdf2md.config.settings import ConversionConfig
from anypdf2md.domain.models import Document


class DoclingBackend:
    """Runs IBM Docling in a separate process, because it can hang and has no time limit."""

    def __init__(self, config: ConversionConfig | None = None) -> None:
        self._worker = WorkerProcess(
            label="Docling",
            converter="anypdf2md.backends.docling_converter:DoclingConverter",
            config=config or ConversionConfig(),
        )

    @property
    def name(self) -> str:
        return "docling"

    def is_available(self) -> bool:
        return importlib.util.find_spec("docling") is not None

    def convert(self, pdf_path: Path) -> Document:
        if not self.is_available():
            raise RuntimeError(
                "Docling is not installed. Install the 'docling' extra: anypdf2md[docling]"
            )
        with with_right_ligatures(pdf_path) as readable:
            document = self._worker.convert(readable)
        document.source_pdf = pdf_path
        return document
