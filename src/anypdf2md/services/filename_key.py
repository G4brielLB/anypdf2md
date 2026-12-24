"""Folder names for general documents, which have no authors and year to build a citekey from."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from anypdf2md.domain.models import Metadata

_MAX_LENGTH = 80


class FilenameKeyGenerator:
    """`Relatório Técnico (v2).pdf` becomes `relatorio-tecnico-v2`."""

    def generate(self, metadata: Metadata, source_pdf: Path) -> str:
        return self._slug(source_pdf.stem) or self._slug(metadata.title) or "document"

    @staticmethod
    def _slug(text: str) -> str:
        ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
        slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
        return slug[:_MAX_LENGTH].rstrip("-")
