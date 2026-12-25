"""Metadata for documents that are not papers."""

from __future__ import annotations

from anypdf2md.domain.models import Document, Metadata
from anypdf2md.metadata.title import resolve_general_title


class GeneralMetadataExtractor:
    """Keeps only what the PDF says about itself.

    A DOI inside a report or book usually belongs to a cited work, so using it would describe the
    wrong document. The creation date of the file is not used either: for a scan or a merged PDF, it
    is the date of the file, not of the document.
    """

    def extract(self, document: Document) -> Metadata:
        meta = document.metadata
        meta.title = resolve_general_title(document)
        meta.doi = ""
        if meta.year_is_guess:
            meta.year, meta.year_is_guess = None, False
        return meta
