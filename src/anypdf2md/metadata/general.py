"""Metadata for documents that are not papers."""

from __future__ import annotations

from anypdf2md.domain.models import Document, Metadata
from anypdf2md.metadata.title import resolve_general_title


class GeneralMetadataExtractor:
    """Keeps only what the PDF says about itself.

    A DOI inside a report or book usually belongs to a cited work, so using it would describe the
    wrong document.
    """

    def extract(self, document: Document) -> Metadata:
        meta = document.metadata
        meta.title = resolve_general_title(document)
        meta.doi = ""
        return meta
