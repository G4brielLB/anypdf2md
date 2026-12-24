"""Bibliographic metadata extractors (local heuristics + optional fail-safe DOI lookup)."""

from anypdf2md.metadata.doi import CrossRefDoiMetadataExtractor
from anypdf2md.metadata.general import GeneralMetadataExtractor
from anypdf2md.metadata.local import LocalAcademicMetadataExtractor

__all__ = [
    "CrossRefDoiMetadataExtractor",
    "GeneralMetadataExtractor",
    "LocalAcademicMetadataExtractor",
]
